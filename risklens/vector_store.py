"""Index only the public project catalog. User uploads never enter this index."""
from functools import lru_cache
from hashlib import sha256
import json
import os
import numpy as np
from .embedding import REV, encode
from .knowledge_catalog import catalog

MODEL = "bge-small-zh-v1.5:int8:" + REV


def passage(doc):
    return " ".join([doc["title"], *doc["terms"], doc["text"]])


def fingerprint(doc):
    return sha256((MODEL + json.dumps(doc, sort_keys=True, ensure_ascii=False)).encode()).hexdigest()


def literal(vector):
    return json.dumps(vector.tolist(), allow_nan=False)


def connect(url):
    import psycopg
    return psycopg.connect(url, sslmode="require", connect_timeout=4)


def sync(url):
    """Explicit admin operation. Prepare embeddings before opening the write transaction."""
    docs, version = catalog()
    with connect(url) as db:
        exists = db.execute("SELECT to_regclass('public.risklens_knowledge_v4')").fetchone()[0]
        previous = dict(db.execute("SELECT id,digest FROM public.risklens_knowledge_v4")) if exists else {}
    changed = [d for d in docs if previous.get(d["id"]) != fingerprint(d)]
    vectors = encode([passage(d) for d in changed]) if changed else []
    with connect(url) as db:
        db.execute("SET LOCAL lock_timeout='5s'")
        db.execute("SELECT pg_advisory_xact_lock(360041782)")
        db.execute("CREATE EXTENSION IF NOT EXISTS vector")
        db.execute("""CREATE TABLE IF NOT EXISTS public.risklens_knowledge_v4 (
            id text PRIMARY KEY, category text NOT NULL, document jsonb NOT NULL,
            digest text NOT NULL, catalog_version text NOT NULL, model text NOT NULL,
            embedding vector(512) NOT NULL)""")
        with db.cursor() as cur:
            if changed:
                cur.executemany("""INSERT INTO public.risklens_knowledge_v4
                    (id,category,document,digest,catalog_version,model,embedding)
                    VALUES (%s,%s,%s,%s,%s,%s,%s::vector)
                    ON CONFLICT (id) DO UPDATE SET category=excluded.category,document=excluded.document,
                    digest=excluded.digest,catalog_version=excluded.catalog_version,
                    model=excluded.model,embedding=excluded.embedding""",
                    [(d["id"],d["category"],json.dumps(d, ensure_ascii=False),fingerprint(d),
                      version,MODEL,literal(v)) for d,v in zip(changed,vectors)])
        # Retired rows are not selected. Never delete records or modify other tables.
        db.execute("""UPDATE public.risklens_knowledge_v4 SET catalog_version=%s
                   WHERE id=ANY(%s) AND model=%s AND catalog_version<>%s""",
                   (version,[d["id"] for d in docs],MODEL,version))
        current = dict(db.execute("SELECT id,digest FROM public.risklens_knowledge_v4 WHERE catalog_version=%s AND model=%s",
                                  (version,MODEL)))
        if current != {d["id"]:fingerprint(d) for d in docs}:
            raise ValueError("知识版本冲突，请重新同步")
    return {"active":len(docs),"encoded":len(changed),"version":version}


@lru_cache(maxsize=2)
def matrix(version):
    docs, actual = catalog()
    if actual != version:
        raise ValueError("知识库已更新")
    return encode([passage(d) for d in docs])


def nearest(question, ids, limit, url=None):
    docs, version = catalog()
    query = encode([question[:1000]])[0]
    if url:
        import psycopg
        try:
            with connect(url) as db:
                db.execute("SET LOCAL statement_timeout='3s'")
                pairs = db.execute("""SELECT id,1-(embedding <=> %s::vector),count(*) OVER()
                    FROM public.risklens_knowledge_v4
                    WHERE catalog_version=%s AND model=%s AND id=ANY(%s)
                    ORDER BY 2 DESC,id LIMIT %s""",
                    (literal(query),version,MODEL,list(ids),limit)).fetchall()
                if pairs and pairs[0][2] == len(ids):
                    return [(i,float(score)) for i,score,_ in pairs], "BGE · Neon PostgreSQL / pgvector"
        except psycopg.Error:
            pass
    scores = matrix(version) @ query
    pairs = [(d["id"],float(s)) for d,s in zip(docs,scores) if d["id"] in ids]
    pairs.sort(key=lambda x:(-x[1],x[0]))
    return pairs[:limit], "BGE · 本地 NumPy"


if __name__ == "__main__":
    from dotenv import load_dotenv
    load_dotenv()
    url = os.environ.get("NEON_DATABASE_URL")
    if not url:
        raise SystemExit("缺少 NEON_DATABASE_URL")
    print(sync(url))
    print(nearest("逾期率异常上升案例", {d["id"] for d in catalog()[0]}, 3, url))

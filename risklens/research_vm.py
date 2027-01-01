"""Fresh WASI CPython per trial, with only a read-only Python standard library."""
import json
import sys
from pathlib import Path
import wasmtime as w

HOME = Path(__file__).resolve().parents[1]/"runtime"/"wasi"
RUN = """
import sys,json
payload=json.loads(sys.argv[1])
ns={}
exec(payload['code'],ns)
f=ns[payload['name']]
answers=[]
for args in payload['args']:
    try:
        answers.append([True,f(*args)])
    except Exception as e:
        answers.append([False,type(e).__name__])
print(json.dumps(answers,allow_nan=False))
"""


def run(data):
    cfg=w.Config()
    cfg.consume_fuel=True
    cfg.cranelift_opt_level="none"
    engine=w.Engine(cfg)
    module=w.Module.from_file(engine,str(HOME/"python.wasm"))
    link=w.Linker(engine)
    link.define_wasi()
    for payload in data:
        output=bytearray()
        def collect(chunk):
            if len(output)+len(chunk)>65536:
                return -1
            output.extend(chunk)
            return len(chunk)
        with w.Store(engine) as store:
            store.set_limits(memory_size=128*1024*1024,instances=2,memories=2)
            store.set_fuel(5000000000)
            wasi=w.WasiConfig()
            wasi.env=[("PYTHONHOME","/"),("PYTHONUTF8","1")]
            wasi.argv=["python","-B","-S","-c",RUN,json.dumps(payload)]
            wasi.preopen_dir(str(HOME/"lib"),"/lib",False)
            wasi.stdout_custom=collect
            wasi.stderr_custom=lambda chunk: len(chunk)
            store.set_wasi(wasi)
            instance=link.instantiate(store,module)
            try:
                instance.exports(store)["_start"](store)
            except w.ExitTrap as exc:
                if exc.code:
                    raise
            yield json.loads(output)


if __name__=="__main__":
    print(json.dumps(list(run(json.loads(sys.stdin.buffer.read(512000))))))

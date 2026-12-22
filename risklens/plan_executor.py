"""One plan per turn. The agent loop owns dispatch, audit and budget."""
from .turn import checkpoint


def execute(steps, run, publish):
    rows = [{"title":step.title,"status":"待执行"} for step in steps]
    records = []

    def show():
        publish([row.copy() for row in rows])

    for step,row in zip(steps,rows):
        checkpoint()
        row["status"] = "执行中"
        show()
        try:
            result = run(step.tool,step.args)
            row["status"] = "已完成"
        except (ValueError,TypeError,KeyError,IndexError) as exc:
            result = {"error":str(exc)[:200]}
            row["status"] = "失败"
            row["reason"] = result["error"]
        records.append(dict(tool=step.tool,args=step.args,result=result))
        show()
    return rows,records

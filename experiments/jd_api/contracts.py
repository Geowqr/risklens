from pydantic import BaseModel,ConfigDict,Field
from risklens.data import FIELDS
class MappingRequest(BaseModel):
    model_config=ConfigDict(extra="forbid")
    source_columns:list[str]=Field(min_length=1,max_length=100)
    mapping:dict[str,str]
def validate_mapping(request):
    r=MappingRequest.model_validate(request)
    if len(r.source_columns)!=len(set(r.source_columns)):raise ValueError("SOURCE_DUPLICATE")
    if any(len(c)>100 for c in r.source_columns):raise ValueError("SOURCE_TOO_LONG")
    if set(r.mapping)-set(FIELDS):raise ValueError("TARGET_NOT_ALLOWED")
    if not set(r.mapping.values())<=set(r.source_columns):raise ValueError("SOURCE_FIELD_MISSING")
    if len(set(r.mapping.values()))!=len(r.mapping):raise ValueError("SOURCE_REUSED")
    return {"valid":True,"mapping":r.mapping,"note":"仅校验结构与存在性，不代替业务语义或用户复核"}

"""Optional loopback experiment; does NOT access Streamlit session data."""
from fastapi import FastAPI,HTTPException
from .contracts import MappingRequest,validate_mapping
app=FastAPI(title="RiskLens 本地映射契约实验",version="1.4.0")
@app.get("/health")
def health():return {"status":"ok","mode":"synthetic_metadata_only"}
@app.post("/v1/validate-mapping")
def mapping(request:MappingRequest):
    try:return validate_mapping(request)
    except ValueError as exc:raise HTTPException(400,detail={"code":str(exc)}) from None

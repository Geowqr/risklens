"""Compatibility view of metrics; editable source is knowledge_base/metrics.json."""
from .knowledge_catalog import catalog

VERSION = "贷后五页口径 v1"
PAGES = ("资产质量总览", "客群与渠道", "逾期迁移", "催收与回收", "放款批次 Vintage")
DOCS = [doc for doc in catalog()[0] if doc["category"] == "metric"]

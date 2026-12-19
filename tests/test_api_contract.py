import importlib.util,unittest
from experiments.jd_api.contracts import validate_mapping
class APISchemaTests(unittest.TestCase):
    def test_valid_metadata(self):
        self.assertTrue(validate_mapping({"source_columns":["用户ID"],"mapping":{"account_id":"用户ID"}})["valid"])
    def test_missing_source(self):
        with self.assertRaises(ValueError):validate_mapping({"source_columns":["用户ID"],"mapping":{"account_id":"不存在"}})
    def test_illegal_target(self):
        with self.assertRaises(ValueError):validate_mapping({"source_columns":["用户ID"],"mapping":{"exec":"用户ID"}})
    def test_source_cannot_be_reused(self):
        with self.assertRaises(ValueError):validate_mapping({"source_columns":["用户ID"],"mapping":{"account_id":"用户ID","customer_id":"用户ID"}})
    @unittest.skipUnless(importlib.util.find_spec("fastapi") and importlib.util.find_spec("httpx"),"Optional HTTP dependencies not installed")
    def test_optional_http_endpoints(self):
        from fastapi.testclient import TestClient
        from experiments.jd_api.app import app
        with TestClient(app) as c:
            self.assertEqual(c.get("/health").status_code,200)
            self.assertEqual(c.post("/v1/validate-mapping",json={"source_columns":["x"],"mapping":{"account_id":"x"}}).status_code,200)
            self.assertEqual(c.post("/v1/validate-mapping",json={"source_columns":["x"],"mapping":{"account_id":"missing"}}).status_code,400)
            self.assertEqual(c.post("/v1/validate-mapping",json={}).status_code,422)
            self.assertEqual(c.get("/v1/validate-mapping").status_code,405)

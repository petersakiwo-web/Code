import importlib.util
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
API_PATH = ROOT / 'src' / 'provision_api' / 'app.py'
WORKER_PATH = ROOT / 'src' / 'provisioner' / 'app.py'

spec_api = importlib.util.spec_from_file_location('api_app', API_PATH)
api_app = importlib.util.module_from_spec(spec_api)
spec_api.loader.exec_module(api_app)

spec_worker = importlib.util.spec_from_file_location('worker_app', WORKER_PATH)
worker_app = importlib.util.module_from_spec(spec_worker)
spec_worker.loader.exec_module(worker_app)


class ProvisioningFlowTests(unittest.TestCase):
    def test_parse_event_body_accepts_json_string(self):
        event = {'body': json.dumps({'resourceType': 's3', 'environment': 'dev'})}
        payload = api_app.parse_event_body(event)
        self.assertEqual(payload['resourceType'], 's3')

    def test_update_status_preserves_history(self):
        class FakeTable:
            def __init__(self):
                self.items = {}
            def get_item(self, Key=None):
                return {'Item': self.items.get(Key['requestId'], {})}
            def put_item(self, Item=None):
                self.items[Item['requestId']] = Item
            def update_item(self, Key=None, UpdateExpression=None, ExpressionAttributeNames=None, ExpressionAttributeValues=None):
                item = self.items.setdefault(Key['requestId'], {})
                if 'status' in ExpressionAttributeValues.values():
                    item['status'] = ExpressionAttributeValues[':status']
                if ':updatedAt' in ExpressionAttributeValues:
                    item['updatedAt'] = ExpressionAttributeValues[':updatedAt']
                if ':history' in ExpressionAttributeValues:
                    item['statusHistory'] = ExpressionAttributeValues[':history']
                if ':stackId' in ExpressionAttributeValues:
                    item['stackId'] = ExpressionAttributeValues[':stackId']
                if ':error' in ExpressionAttributeValues:
                    item['errorMessage'] = ExpressionAttributeValues[':error']

        table = FakeTable()
        table.put_item(Item={'requestId': '123', 'statusHistory': []})
        worker_app.update_status(table, '123', 'processing', {'statusHistory': []})
        self.assertEqual(table.get_item(Key={'requestId': '123'})['Item']['status'], 'processing')
        self.assertEqual(len(table.get_item(Key={'requestId': '123'})['Item']['statusHistory']), 1)


if __name__ == '__main__':
    unittest.main()

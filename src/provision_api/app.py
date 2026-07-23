import json
import os
import uuid
from datetime import datetime, timezone

try:
    import boto3
    from botocore.exceptions import ClientError
except ImportError:  # pragma: no cover - local dev fallback
    boto3 = None
    ClientError = Exception


AWS_REGION = os.environ.get('AWS_REGION', os.environ.get('AWS_DEFAULT_REGION', 'us-east-1'))

if boto3 is not None:
    dynamodb = boto3.resource('dynamodb', region_name=AWS_REGION)
    sqs = boto3.client('sqs', region_name=AWS_REGION)
    ssm = boto3.client('ssm', region_name=AWS_REGION)
else:
    dynamodb = None
    sqs = None
    ssm = None

TABLE_NAME = os.environ.get('REQUEST_TABLE_NAME')
QUEUE_URL = os.environ.get('REQUEST_QUEUE_URL')
POLICY_PARAM_NAME = os.environ.get('POLICY_PARAM_NAME', '/sakiwo/provisioning/policies')

DEFAULT_POLICY = {
    'allowedResourceTypes': ['s3', 'dynamodb', 'lambda'],
    'deniedResourceTypes': [],
    'productionJustificationRequired': True,
    'reviewedRequiredForSizeGb': 100,
}


class ValidationError(Exception):
    pass


def lambda_handler(event, context):
    try:
        body = parse_event_body(event)
        policy = load_policy()
        validate_request(body, policy)

        request_id = str(uuid.uuid4())
        now = datetime.now(timezone.utc).isoformat()

        request_record = {
            'requestId': request_id,
            'status': 'pending',
            'createdAt': now,
            'updatedAt': now,
            'requestor': str(body.get('requestor', 'unknown')).strip() or 'unknown',
            'resourceType': str(body.get('resourceType', '')).strip().lower(),
            'environment': str(body.get('environment', '')).strip().lower(),
            'justification': str(body.get('justification', '')).strip(),
            'reviewed': bool(body.get('reviewed', False)),
            'resourceName': str(body.get('resourceName', '')).strip(),
            'stackId': '',
            'errorMessage': '',
            'statusHistory': [
                {'status': 'pending', 'timestamp': now}
            ],
        }

        table = dynamodb.Table(TABLE_NAME)
        table.put_item(Item=request_record)

        sqs.send_message(
            QueueUrl=QUEUE_URL,
            MessageBody=json.dumps({'requestId': request_id})
        )

        return {
            'statusCode': 202,
            'headers': {'Content-Type': 'application/json'},
            'body': json.dumps({'requestId': request_id, 'status': 'pending'})
        }
    except ValidationError as exc:
        return {
            'statusCode': 400,
            'headers': {'Content-Type': 'application/json'},
            'body': json.dumps({'error': str(exc)})
        }
    except Exception as exc:  # pragma: no cover - simple guard
        return {
            'statusCode': 500,
            'headers': {'Content-Type': 'application/json'},
            'body': json.dumps({'error': str(exc)})
        }


def parse_event_body(event):
    if 'body' in event and event['body']:
        if isinstance(event['body'], str):
            return json.loads(event['body'])
        return event['body']
    return event


def load_policy():
    try:
        response = ssm.get_parameter(Name=POLICY_PARAM_NAME, WithDecryption=False)
        return json.loads(response['Parameter']['Value'])
    except ClientError as exc:
        if exc.response['Error']['Code'] != 'ParameterNotFound':
            raise
        return DEFAULT_POLICY
    except Exception:
        return DEFAULT_POLICY


def validate_request(body, policy):
    resource_type = str(body.get('resourceType', '')).strip().lower()
    environment = str(body.get('environment', '')).strip().lower()
    justification = str(body.get('justification', '')).strip()
    resource_name = str(body.get('resourceName', '')).strip()

    if not resource_type:
        raise ValidationError('resourceType is required')
    if not resource_name:
        raise ValidationError('resourceName is required')
    if resource_type in set(policy.get('deniedResourceTypes', [])):
        raise ValidationError(f'{resource_type} is not allowed')
    if resource_type not in set(policy.get('allowedResourceTypes', [])):
        raise ValidationError(f'{resource_type} is not allowed')
    if policy.get('productionJustificationRequired', False) and environment == 'prod' and not justification:
        raise ValidationError('a justification is required for production resources')

    size_gb = body.get('sizeGb')
    if size_gb is not None:
        try:
            size_gb = int(size_gb)
        except (TypeError, ValueError):
            raise ValidationError('sizeGb must be an integer')
        threshold = int(policy.get('reviewedRequiredForSizeGb', 0))
        if size_gb >= threshold and not bool(body.get('reviewed', False)):
            raise ValidationError('requests above the review threshold require reviewed=true')

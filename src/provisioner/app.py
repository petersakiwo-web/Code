import json
import os
import time
from datetime import datetime, timezone

try:
    import boto3
except ImportError:  # pragma: no cover - local dev fallback
    boto3 = None


AWS_REGION = os.environ.get('AWS_REGION', os.environ.get('AWS_DEFAULT_REGION', 'us-east-1'))

if boto3 is not None:
    dynamodb = boto3.resource('dynamodb', region_name=AWS_REGION)
    cloudformation = boto3.client('cloudformation', region_name=AWS_REGION)
    sns = boto3.client('sns', region_name=AWS_REGION)
else:
    dynamodb = None
    cloudformation = None
    sns = None

TABLE_NAME = os.environ.get('REQUEST_TABLE_NAME')
SNS_TOPIC_ARN = os.environ.get('SNS_TOPIC_ARN')

STACK_TEMPLATE = {
    'AWSTemplateFormatVersion': '2010-09-09',
    'Parameters': {
        'ResourceName': {'Type': 'String'},
        'Environment': {'Type': 'String', 'Default': 'dev'}
    },
    'Resources': {
        'ProvisioningBucket': {
            'Type': 'AWS::S3::Bucket',
            'Properties': {
                'BucketName': {'Fn::Sub': '${AWS::StackName}-${ResourceName}-${Environment}'}
            }
        }
    }
}


def lambda_handler(event, context):
    for record in event.get('Records', []):
        payload = json.loads(record['body'])
        request_id = payload['requestId']
        table = dynamodb.Table(TABLE_NAME)
        item = table.get_item(Key={'requestId': request_id}).get('Item')
        if not item:
            continue

        update_status(table, request_id, 'processing', item)
        try:
            stack_name = f"sakiwo-{request_id[:8]}"
            response = cloudformation.create_stack(
                StackName=stack_name,
                TemplateBody=json.dumps(STACK_TEMPLATE),
                Parameters=[
                    {'ParameterKey': 'ResourceName', 'ParameterValue': item.get('resourceName', 'example-resource')},
                    {'ParameterKey': 'Environment', 'ParameterValue': item.get('environment', 'dev')}
                ],
                Capabilities=['CAPABILITY_IAM'],
                Tags=[{'Key': 'RequestId', 'Value': request_id}]
            )
            stack_id = response.get('StackId', '')
            update_status(table, request_id, 'provisioning', item, stack_id=stack_id)
            wait_for_completion(table, request_id, stack_name, stack_id, item)
        except Exception as exc:
            update_status(table, request_id, 'failed', item, error=str(exc))
            publish_notification(request_id, item, 'failed', str(exc))


def update_status(table, request_id, status, item, stack_id='', error=''):
    now = datetime.now(timezone.utc).isoformat()
    update_expression = 'SET #status = :status, updatedAt = :updatedAt'
    expression_attribute_names = {'#status': 'status'}
    expression_attribute_values = {
        ':status': status,
        ':updatedAt': now,
        ':statusMarker': 'status',
    }

    if stack_id:
        update_expression += ', stackId = :stackId'
        expression_attribute_values[':stackId'] = stack_id
    if error:
        update_expression += ', errorMessage = :error'
        expression_attribute_values[':error'] = error

    table.update_item(
        Key={'requestId': request_id},
        UpdateExpression=update_expression,
        ExpressionAttributeNames=expression_attribute_names,
        ExpressionAttributeValues=expression_attribute_values,
    )

    history = list(item.get('statusHistory', []))
    history.append({'status': status, 'timestamp': now})
    table.update_item(
        Key={'requestId': request_id},
        UpdateExpression='SET statusHistory = :history',
        ExpressionAttributeValues={':history': history},
    )


def wait_for_completion(table, request_id, stack_name, stack_id, item):
    for _ in range(20):
        details = cloudformation.describe_stacks(StackName=stack_name)
        stack = details['Stacks'][0]
        status = stack['StackStatus']
        if status in {'CREATE_COMPLETE', 'UPDATE_COMPLETE'}:
            update_status(table, request_id, 'completed', item, stack_id=stack_id)
            publish_notification(request_id, item, 'completed', '')
            return
        if status in {'CREATE_FAILED', 'ROLLBACK_COMPLETE', 'DELETE_COMPLETE', 'DELETE_FAILED', 'UPDATE_ROLLBACK_COMPLETE', 'UPDATE_FAILED'}:
            update_status(table, request_id, 'failed', item, stack_id=stack_id, error=status)
            publish_notification(request_id, item, 'failed', status)
            return
        time.sleep(10)

    update_status(table, request_id, 'failed', item, stack_id=stack_id, error='Provisioning timed out')
    publish_notification(request_id, item, 'failed', 'Provisioning timed out')


def publish_notification(request_id, item, status, error_message):
    message = {
        'requestId': request_id,
        'resourceName': item.get('resourceName', 'unknown'),
        'status': status,
        'errorMessage': error_message,
        'requestor': item.get('requestor', 'unknown')
    }
    sns.publish(TopicArn=SNS_TOPIC_ARN, Message=json.dumps(message))

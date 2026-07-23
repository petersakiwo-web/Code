# Sakiwo Self-Service Window

This repository contains a lightweight serverless provisioning workflow that accepts resource requests through an API, validates them against configurable policy rules, enqueues them for async processing, records the full lifecycle in DynamoDB, and publishes completion notifications to SNS. The implementation is configured to target the us-east-1 AWS region by default.

## What is included
- A REST API endpoint implemented as an AWS Lambda function for request intake.
- A policy validation layer that reads rules from SSM Parameter Store.
- An SQS queue that decouples the API from provisioning work.
- A worker Lambda that creates a CloudFormation stack and polls for completion.
- A DynamoDB table that acts as the audit trail and source of truth.
- An SNS topic plus an SQS subscription that delivers self-contained notifications.
- A simple web form that posts to the API for manual testing.

## Architecture summary
1. A developer submits a provisioning request to the API.
2. The API validates the request against policy rules from SSM.
3. If valid, the API writes a request record to DynamoDB and sends a message to SQS.
4. The worker Lambda picks the message up, creates a CloudFormation stack, and tracks stack status.
5. The request record is updated as the stack transitions through pending, processing, provisioning, completed, or failed.
6. A self-contained notification is published to SNS when the request reaches a terminal state.

## Why this design
- It is inexpensive when idle because Lambda, SQS, SNS, and on-demand DynamoDB only cost when used.
- DynamoDB is the single source of truth for the audit log.
- SQS makes provisioning asynchronous so the API returns immediately.
- SSM Parameter Store keeps validation rules configurable without changing code.

## Deployment
1. Deploy the SAM template with the AWS SAM CLI, for example:
   ```bash
   sam deploy --template-file template.yaml --stack-name sakiwo-stack --capabilities CAPABILITY_IAM --resolve-s3
   ```
2. Create the policy parameter in SSM:
   ```bash
   aws ssm put-parameter \
     --name /sakiwo/provisioning/policies \
     --type String \
     --value '{"allowedResourceTypes":["s3","dynamodb","lambda"],"deniedResourceTypes":[],"productionJustificationRequired":true,"reviewedRequiredForSizeGb":100}' \
     --overwrite
   ```

## Testing end to end
1. Invoke the API endpoint with a JSON body such as:
   ```bash
   curl -X POST https://<api-id>.execute-api.<region>.amazonaws.com/prod/provision \
     -H 'Content-Type: application/json' \
     -d '{"requestor":"alice","resourceType":"s3","environment":"dev","resourceName":"demo-bucket","justification":"temporary test"}'
   ```
2. Capture the returned request ID.
3. Query DynamoDB for the same request ID to inspect status updates.
4. Read from the notification SQS queue to confirm the terminal notification payload.

## Known limitations
- The worker currently uses a simple CloudFormation template that creates an S3 bucket, so it is a proof of concept rather than a full multi-service provisioner.
- The implementation assumes the stack will complete within the Lambda timeout window; long-running provisioning would need a more durable state machine.
- Notification delivery failures are not retried beyond the SNS/SQS path provided by AWS.
- The current implementation does not create a real developer-scoped IAM role for the child resources; that would require a more sophisticated parameterized template.

## Component roles
- API Lambda: receives requests, validates them, persists them, and enqueues work.
- Worker Lambda: consumes from SQS, creates a CloudFormation stack, and updates request status.
- DynamoDB: stores the audit trail and request lifecycle.
- SQS: decouples the intake path from the provisioning path.
- SNS/SQS subscription: sends the final notification to subscribers.
- SSM Parameter Store: stores policy rules outside application code.

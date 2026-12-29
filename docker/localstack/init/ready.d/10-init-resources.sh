#!/bin/sh
set -eu

BUCKET="${ENTERPRISE_RAG_DOCUMENTS_BUCKET:-enterprise-rag-documents}"
REGION="${AWS_DEFAULT_REGION:-us-east-1}"

awslocal s3api head-bucket --bucket "$BUCKET" >/dev/null 2>&1 || \
  awslocal s3 mb "s3://$BUCKET" >/dev/null

DLQ_URL="$(awslocal sqs create-queue --queue-name document-ingestion-dlq --query QueueUrl --output text)"
DLQ_ARN="$(awslocal sqs get-queue-attributes --queue-url "$DLQ_URL" --attribute-names QueueArn --query Attributes.QueueArn --output text)"
ATTRIBUTES="$(python -c 'import json,sys; print(json.dumps({"VisibilityTimeout":"60","RedrivePolicy":json.dumps({"deadLetterTargetArn":sys.argv[1],"maxReceiveCount":"5"})}))' "$DLQ_ARN")"
awslocal sqs create-queue \
  --queue-name document-ingestion \
  --attributes "$ATTRIBUTES" >/dev/null

INDEXING_DLQ_URL="$(awslocal sqs create-queue --queue-name document-indexing-dlq --query QueueUrl --output text)"
INDEXING_DLQ_ARN="$(awslocal sqs get-queue-attributes --queue-url "$INDEXING_DLQ_URL" --attribute-names QueueArn --query Attributes.QueueArn --output text)"
INDEXING_ATTRIBUTES="$(python -c 'import json,sys; print(json.dumps({"VisibilityTimeout":"60","RedrivePolicy":json.dumps({"deadLetterTargetArn":sys.argv[1],"maxReceiveCount":"5"})}))' "$INDEXING_DLQ_ARN")"
awslocal sqs create-queue \
  --queue-name document-indexing \
  --attributes "$INDEXING_ATTRIBUTES" >/dev/null
printf 'LocalStack bucket and ingestion/indexing queues are ready in %s.\n' "$REGION"

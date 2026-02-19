# Step 1 Deliverables

- CDK app structure is in place.
- Foundation infra stack includes S3, DynamoDB, SQS+DLQ, and KMS.
- Dev environment uses destroyable resources; prod uses retained resources.

## Verify locally

```bash
source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
pytest -q
cdk synth
```

## First deployment

```bash
export AWS_PROFILE=doc-orchestrator-dev
export AWS_REGION=us-east-1
ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
cdk bootstrap aws://${ACCOUNT_ID}/${AWS_REGION}
cdk deploy --context stage=dev
```

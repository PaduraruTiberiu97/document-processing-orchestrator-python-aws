from pathlib import Path

from aws_cdk import (
    CfnOutput,
    Duration,
    RemovalPolicy,
    Stack,
    Tags,
    aws_apigatewayv2 as apigwv2,
    aws_apigatewayv2_integrations as apigwv2_integrations,
    aws_dynamodb as dynamodb,
    aws_kms as kms,
    aws_lambda as _lambda,
    aws_s3 as s3,
    aws_sqs as sqs,
)
from constructs import Construct


class FoundationStack(Stack):
    # Builds all baseline infrastructure for a single deployment stage.
    # This constructor runs during `cdk synth/deploy` and wires storage,
    # messaging, API, compute, IAM permissions, and stack outputs.
    def __init__(self, scope: Construct, construct_id: str, stage: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        is_prod = stage.lower() == "prod"
        data_removal_policy = RemovalPolicy.RETAIN if is_prod else RemovalPolicy.DESTROY

        data_key = kms.Key(
            self,
            "DataKey",
            alias=f"alias/doc-orchestrator-{stage}",
            enable_key_rotation=True,
            removal_policy=data_removal_policy,
        )

        raw_invoices_bucket = s3.Bucket(
            self,
            "RawInvoicesBucket",
            bucket_name=f"doc-orchestrator-raw-invoices-{stage}-{self.account}-{self.region}",
            encryption=s3.BucketEncryption.KMS,
            encryption_key=data_key,
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            enforce_ssl=True,
            versioned=True,
            lifecycle_rules=[
                s3.LifecycleRule(
                    enabled=True,
                    noncurrent_version_expiration=Duration.days(30),
                )
            ],
            removal_policy=data_removal_policy,
            auto_delete_objects=not is_prod,
        )

        jobs_table = dynamodb.Table(
            self,
            "JobsTable",
            table_name=f"doc-orchestrator-jobs-{stage}",
            partition_key=dynamodb.Attribute(name="pk", type=dynamodb.AttributeType.STRING),
            sort_key=dynamodb.Attribute(name="sk", type=dynamodb.AttributeType.STRING),
            billing_mode=dynamodb.BillingMode.PAY_PER_REQUEST,
            point_in_time_recovery_specification=dynamodb.PointInTimeRecoverySpecification(
                point_in_time_recovery_enabled=True,
            ),
            encryption=dynamodb.TableEncryption.CUSTOMER_MANAGED,
            encryption_key=data_key,
            removal_policy=data_removal_policy,
        )

        jobs_table.add_global_secondary_index(
            index_name="gsi1",
            partition_key=dynamodb.Attribute(name="gsi1pk", type=dynamodb.AttributeType.STRING),
            sort_key=dynamodb.Attribute(name="gsi1sk", type=dynamodb.AttributeType.STRING),
            projection_type=dynamodb.ProjectionType.ALL,
        )

        invoice_processing_dlq = sqs.Queue(
            self,
            "InvoiceProcessingDlq",
            queue_name=f"doc-orchestrator-invoice-processing-dlq-{stage}",
            encryption=sqs.QueueEncryption.KMS,
            encryption_master_key=data_key,
            retention_period=Duration.days(14),
        )

        invoice_processing_queue = sqs.Queue(
            self,
            "InvoiceProcessingQueue",
            queue_name=f"doc-orchestrator-invoice-processing-{stage}",
            encryption=sqs.QueueEncryption.KMS,
            encryption_master_key=data_key,
            visibility_timeout=Duration.minutes(5),
            retention_period=Duration.days(4),
            dead_letter_queue=sqs.DeadLetterQueue(
                max_receive_count=5,
                queue=invoice_processing_dlq,
            ),
        )

        lambda_asset_path = Path(__file__).resolve().parent.parent / "lambdas" / "api"

        create_job_function = _lambda.Function(
            self,
            "CreateJobFunction",
            function_name=f"doc-orchestrator-create-job-{stage}",
            runtime=_lambda.Runtime.PYTHON_3_12,
            code=_lambda.Code.from_asset(str(lambda_asset_path)),
            handler="create_job.handler",
            timeout=Duration.seconds(30),
            environment={
                "TABLE_NAME": jobs_table.table_name,
                "BUCKET_NAME": raw_invoices_bucket.bucket_name,
                "UPLOAD_URL_TTL_SECONDS": "900",
            },
        )

        get_job_status_function = _lambda.Function(
            self,
            "GetJobStatusFunction",
            function_name=f"doc-orchestrator-get-job-status-{stage}",
            runtime=_lambda.Runtime.PYTHON_3_12,
            code=_lambda.Code.from_asset(str(lambda_asset_path)),
            handler="get_job_status.handler",
            timeout=Duration.seconds(15),
            environment={
                "TABLE_NAME": jobs_table.table_name,
            },
        )

        jobs_table.grant_read_write_data(create_job_function)
        jobs_table.grant_read_data(get_job_status_function)
        raw_invoices_bucket.grant_put(create_job_function, "uploads/*")

        ingestion_api = apigwv2.HttpApi(
            self,
            "IngestionApi",
            api_name=f"doc-orchestrator-ingestion-api-{stage}",
            cors_preflight=apigwv2.CorsPreflightOptions(
                allow_origins=["*"],
                allow_headers=["content-type", "authorization"],
                allow_methods=[
                    apigwv2.CorsHttpMethod.GET,
                    apigwv2.CorsHttpMethod.POST,
                    apigwv2.CorsHttpMethod.OPTIONS,
                ],
                max_age=Duration.days(10),
            ),
        )

        ingestion_api.add_routes(
            path="/jobs",
            methods=[apigwv2.HttpMethod.POST],
            integration=apigwv2_integrations.HttpLambdaIntegration(
                "CreateJobIntegration",
                handler=create_job_function,
            ),
        )

        ingestion_api.add_routes(
            path="/jobs/{jobId}",
            methods=[apigwv2.HttpMethod.GET],
            integration=apigwv2_integrations.HttpLambdaIntegration(
                "GetJobStatusIntegration",
                handler=get_job_status_function,
            ),
        )

        if not is_prod:
            invoice_processing_dlq.apply_removal_policy(RemovalPolicy.DESTROY)
            invoice_processing_queue.apply_removal_policy(RemovalPolicy.DESTROY)

        Tags.of(self).add("project", "doc-orchestrator")
        Tags.of(self).add("stage", stage)
        Tags.of(self).add("managed-by", "cdk")

        CfnOutput(self, "RawInvoicesBucketName", value=raw_invoices_bucket.bucket_name)
        CfnOutput(self, "JobsTableName", value=jobs_table.table_name)
        CfnOutput(self, "InvoiceProcessingQueueUrl", value=invoice_processing_queue.queue_url)
        CfnOutput(self, "IngestionApiBaseUrl", value=ingestion_api.api_endpoint)

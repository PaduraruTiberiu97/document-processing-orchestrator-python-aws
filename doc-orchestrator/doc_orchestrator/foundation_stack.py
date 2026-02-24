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
    aws_lambda_event_sources as lambda_event_sources,
    aws_s3 as s3,
    aws_s3_notifications as s3_notifications,
    aws_sqs as sqs,
    aws_stepfunctions as sfn,
    aws_stepfunctions_tasks as sfn_tasks,
    aws_iam as iam,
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

        # Separate key avoids circular dependencies between S3 bucket encryption
        # and S3 -> SQS notification encryption permissions.
        queue_key = kms.Key(
            self,
            "QueueKey",
            alias=f"alias/doc-orchestrator-queue-{stage}",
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
            encryption_master_key=queue_key,
            retention_period=Duration.days(14),
        )

        invoice_processing_queue = sqs.Queue(
            self,
            "InvoiceProcessingQueue",
            queue_name=f"doc-orchestrator-invoice-processing-{stage}",
            encryption=sqs.QueueEncryption.KMS,
            encryption_master_key=queue_key,
            visibility_timeout=Duration.minutes(5),
            retention_period=Duration.days(4),
            dead_letter_queue=sqs.DeadLetterQueue(
                max_receive_count=5,
                queue=invoice_processing_dlq,
            ),
        )

        api_lambda_asset_path = Path(__file__).resolve().parent.parent / "lambdas" / "api"
        worker_lambda_asset_path = Path(__file__).resolve().parent.parent / "lambdas" / "workers"
        workflow_lambda_asset_path = Path(__file__).resolve().parent.parent / "lambdas" / "workflow"

        create_job_function = _lambda.Function(
            self,
            "CreateJobFunction",
            function_name=f"doc-orchestrator-create-job-{stage}",
            runtime=_lambda.Runtime.PYTHON_3_12,
            code=_lambda.Code.from_asset(str(api_lambda_asset_path)),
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
            code=_lambda.Code.from_asset(str(api_lambda_asset_path)),
            handler="get_job_status.handler",
            timeout=Duration.seconds(15),
            environment={
                "TABLE_NAME": jobs_table.table_name,
            },
        )

        upload_event_worker_function = _lambda.Function(
            self,
            "UploadEventWorkerFunction",
            function_name=f"doc-orchestrator-upload-event-worker-{stage}",
            runtime=_lambda.Runtime.PYTHON_3_12,
            code=_lambda.Code.from_asset(str(worker_lambda_asset_path)),
            handler="upload_event_worker.handler",
            timeout=Duration.seconds(60),
            environment={
                "TABLE_NAME": jobs_table.table_name,
            },
        )

        set_processing_function = _lambda.Function(
            self,
            "SetProcessingFunction",
            function_name=f"doc-orchestrator-set-processing-{stage}",
            runtime=_lambda.Runtime.PYTHON_3_12,
            code=_lambda.Code.from_asset(str(workflow_lambda_asset_path)),
            handler="set_processing.handler",
            timeout=Duration.seconds(30),
            environment={"TABLE_NAME": jobs_table.table_name},
        )

        extract_textract_function = _lambda.Function(
            self,
            "ExtractMockFunction",
            function_name=f"doc-orchestrator-extract-mock-{stage}",
            runtime=_lambda.Runtime.PYTHON_3_12,
            code=_lambda.Code.from_asset(str(workflow_lambda_asset_path)),
            handler="extract_textract.handler",
            timeout=Duration.minutes(2),
            memory_size=1024,
        )

        validate_extraction_function = _lambda.Function(
            self,
            "ValidateExtractionFunction",
            function_name=f"doc-orchestrator-validate-extraction-{stage}",
            runtime=_lambda.Runtime.PYTHON_3_12,
            code=_lambda.Code.from_asset(str(workflow_lambda_asset_path)),
            handler="validate_extraction.handler",
            timeout=Duration.seconds(30),
            environment={"TABLE_NAME": jobs_table.table_name},
        )

        set_completed_function = _lambda.Function(
            self,
            "SetCompletedFunction",
            function_name=f"doc-orchestrator-set-completed-{stage}",
            runtime=_lambda.Runtime.PYTHON_3_12,
            code=_lambda.Code.from_asset(str(workflow_lambda_asset_path)),
            handler="set_completed.handler",
            timeout=Duration.seconds(30),
            environment={"TABLE_NAME": jobs_table.table_name},
        )

        set_failed_function = _lambda.Function(
            self,
            "SetFailedFunction",
            function_name=f"doc-orchestrator-set-failed-{stage}",
            runtime=_lambda.Runtime.PYTHON_3_12,
            code=_lambda.Code.from_asset(str(workflow_lambda_asset_path)),
            handler="set_failed.handler",
            timeout=Duration.seconds(30),
            environment={"TABLE_NAME": jobs_table.table_name},
        )

        set_processing_task = sfn_tasks.LambdaInvoke(
            self, "SetProcessingTask", lambda_function=set_processing_function, output_path="$.Payload"
        )
        extract_textract_task = sfn_tasks.LambdaInvoke(
            self, "ExtractTextractTask", lambda_function=extract_textract_function, output_path="$.Payload"
        )
        set_completed_task = sfn_tasks.LambdaInvoke(
            self, "SetCompletedTask", lambda_function=set_completed_function, output_path="$.Payload"
        )
        set_failed_task = sfn_tasks.LambdaInvoke(
            self, "SetFailedTask", lambda_function=set_failed_function, output_path="$.Payload"
        )
        validate_extraction_task = sfn_tasks.LambdaInvoke(
            self, "ValidateExtractionTask", lambda_function=validate_extraction_function, output_path="$.Payload"
        )

        extract_textract_task.add_retry(max_attempts=2, interval=Duration.seconds(2), backoff_rate=2.0)

        set_processing_task.add_catch(set_failed_task, result_path="$.error")
        extract_textract_task.add_catch(set_failed_task, result_path="$.error")
        validate_extraction_task.add_catch(set_failed_task, result_path="$.error")
        set_completed_task.add_catch(set_failed_task, result_path="$.error")

        workflow_definition = (
            sfn.Chain.start(set_processing_task)
            .next(extract_textract_task)
            .next(validate_extraction_task)
            .next(set_completed_task)
        )

        invoice_processing_state_machine = sfn.StateMachine(
            self,
            "InvoiceProcessingStateMachine",
            state_machine_name=f"doc-orchestrator-invoice-processing-sm-{stage}",
            definition_body=sfn.DefinitionBody.from_chainable(workflow_definition),
            timeout=Duration.minutes(5),
        )

        jobs_table.grant_read_write_data(create_job_function)
        jobs_table.grant_read_data(get_job_status_function)
        jobs_table.grant_read_write_data(upload_event_worker_function)
        jobs_table.grant_read_write_data(set_processing_function)
        jobs_table.grant_read_write_data(set_completed_function)
        jobs_table.grant_read_write_data(set_failed_function)
        jobs_table.grant_read_write_data(validate_extraction_function)

        raw_invoices_bucket.grant_put(create_job_function, "uploads/*")
        raw_invoices_bucket.grant_read(extract_textract_function, "uploads/*")

        invoice_processing_queue.grant_consume_messages(upload_event_worker_function)
        invoice_processing_state_machine.grant_start_execution(upload_event_worker_function)

        upload_event_worker_function.add_environment(
            "STATE_MACHINE_ARN",
            invoice_processing_state_machine.state_machine_arn,
        )

        extract_textract_function.add_to_role_policy(
            iam.PolicyStatement(
                actions=["textract:AnalyzeExpense"],
                resources=["*"],
            )
        )

        raw_invoices_bucket.add_event_notification(
            s3.EventType.OBJECT_CREATED,
            s3_notifications.SqsDestination(invoice_processing_queue),
            s3.NotificationKeyFilter(prefix="uploads/"),
        )

        upload_event_worker_function.add_event_source(
            lambda_event_sources.SqsEventSource(
                invoice_processing_queue,
                batch_size=10,
                report_batch_item_failures=True,
            )
        )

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
        CfnOutput(self, "UploadEventWorkerFunctionName", value=upload_event_worker_function.function_name)
        CfnOutput(self, "InvoiceProcessingStateMachineArn", value=invoice_processing_state_machine.state_machine_arn, )

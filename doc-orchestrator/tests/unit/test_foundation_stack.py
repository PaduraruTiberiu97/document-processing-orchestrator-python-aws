import aws_cdk as cdk
from aws_cdk.assertions import Match, Template

from doc_orchestrator.foundation_stack import FoundationStack


# Validates that the synthesized CDK template contains the expected
# Step 1/2/3 infrastructure resources, Lambda configs, and API routes.
def test_foundation_resources_created() -> None:
    app = cdk.App()
    stack = FoundationStack(app, "TestFoundationStack", stage="dev")
    template = Template.from_stack(stack)

    template.resource_count_is("AWS::S3::Bucket", 1)
    template.resource_count_is("AWS::DynamoDB::Table", 1)
    template.resource_count_is("AWS::SQS::Queue", 2)
    template.resource_count_is("AWS::KMS::Key", 2)
    template.resource_count_is("AWS::ApiGatewayV2::Api", 1)
    template.resource_count_is("AWS::StepFunctions::StateMachine", 1)
    template.has_resource_properties("AWS::Lambda::Function", {"Handler": "set_processing.handler"})
    template.has_resource_properties("AWS::Lambda::Function", {"Handler": "extract_textract.handler"})
    template.has_resource_properties("AWS::Lambda::Function", {"Handler": "set_completed.handler"})
    template.has_resource_properties("AWS::Lambda::Function", {"Handler": "set_failed.handler"})
    template.has_resource_properties("AWS::Lambda::Function", {"Handler": "validate_extraction.handler"})

    template.has_resource_properties(
        "AWS::Lambda::Function",
        {
            "Handler": "create_job.handler",
            "Runtime": "python3.12",
            "Environment": {
                "Variables": {
                    "TABLE_NAME": Match.any_value(),
                    "BUCKET_NAME": Match.any_value(),
                    "UPLOAD_URL_TTL_SECONDS": "900",
                }
            },
        },
    )

    template.has_resource_properties(
        "AWS::Lambda::Function",
        {
            "Handler": "get_job_status.handler",
            "Runtime": "python3.12",
            "Environment": {
                "Variables": {
                    "TABLE_NAME": Match.any_value(),
                }
            },
        },
    )

    template.has_resource_properties(
        "AWS::Lambda::Function",
        {
            "Handler": "upload_event_worker.handler",
            "Runtime": "python3.12",
            "Environment": {
                "Variables": {
                    "TABLE_NAME": Match.any_value(),
                }
            },
        },
    )

    template.has_resource_properties("AWS::ApiGatewayV2::Route", {"RouteKey": "POST /jobs"})
    template.has_resource_properties("AWS::ApiGatewayV2::Route", {"RouteKey": "GET /jobs/{jobId}"})

#!/usr/bin/env python3
import os

import aws_cdk as cdk

from doc_orchestrator.foundation_stack import FoundationStack

app = cdk.App()
stage = app.node.try_get_context("stage") or "dev"

env = cdk.Environment(
    account=app.node.try_get_context("account") or os.getenv("CDK_DEFAULT_ACCOUNT"),
    region=app.node.try_get_context("region") or os.getenv("CDK_DEFAULT_REGION") or "us-east-1",
)

FoundationStack(
    app,
    f"DocOrchestratorFoundation-{stage}",
    stage=stage,
    env=env,
)

app.synth()

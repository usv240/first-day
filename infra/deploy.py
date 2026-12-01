"""Deploy First Day to your own AWS account with boto3 only.

Creates (or updates): a DynamoDB table, two IAM roles, one Lambda function with a
public Function URL, and the permission EventBridge Scheduler needs to call it back.

Usage:  python infra/deploy.py            (build + deploy)
        python infra/deploy.py --skip-deps (reuse the dependency folder, faster)
"""
import io
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile

import boto3
from botocore.exceptions import ClientError

REGION = os.environ.get("FD_REGION", "us-west-2")
NAME = "first-day"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILD = os.path.join(ROOT, "build")
DEPS = os.path.join(BUILD, "deps")
MODEL_ID = os.environ.get("FD_MODEL_ID", "us.anthropic.claude-sonnet-4-6")
FAST_MODEL_ID = os.environ.get("FD_FAST_MODEL_ID", MODEL_ID)

session = boto3.Session(region_name=REGION)
iam = session.client("iam")
ddb = session.client("dynamodb")
lam = session.client("lambda")
s3 = session.client("s3")
account = session.client("sts").get_caller_identity()["Account"]
BUCKET = f"{NAME}-artifacts-{account}-{REGION}"


PLACEHOLDER = (
    "def handler(event, context):\n"
    "    return {'statusCode': 200, 'headers': {'content-type': 'text/html'},"
    " 'body': '<h1>First Day</h1><p>Deploying. Back in a minute.</p>'}\n"
)


def log(msg):
    print(f"[deploy] {msg}", flush=True)


def ensure_table():
    try:
        ddb.create_table(
            TableName=NAME,
            AttributeDefinitions=[{"AttributeName": "pk", "AttributeType": "S"}],
            KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}],
            BillingMode="PAY_PER_REQUEST",
        )
        log("table created")
    except ClientError as e:
        if e.response["Error"]["Code"] != "ResourceInUseException":
            raise
    ddb.get_waiter("table_exists").wait(TableName=NAME)
    try:  # backup: point-in-time recovery, 35 days of restore points
        ddb.update_continuous_backups(TableName=NAME, PointInTimeRecoverySpecification={"PointInTimeRecoveryEnabled": True})
    except ClientError as e:
        log(f"PITR: {str(e)[:100]}")
    return f"arn:aws:dynamodb:{REGION}:{account}:table/{NAME}"


def ensure_role(role_name, service, policy):
    trust = {
        "Version": "2012-10-17",
        "Statement": [{"Effect": "Allow", "Principal": {"Service": service}, "Action": "sts:AssumeRole"}],
    }
    created = False
    try:
        arn = iam.create_role(RoleName=role_name, AssumeRolePolicyDocument=json.dumps(trust))["Role"]["Arn"]
        created = True
    except ClientError as e:
        if e.response["Error"]["Code"] != "EntityAlreadyExists":
            raise
        arn = iam.get_role(RoleName=role_name)["Role"]["Arn"]
    iam.put_role_policy(RoleName=role_name, PolicyName="inline", PolicyDocument=json.dumps(policy))
    return arn, created


def ensure_state_machine(name, arn, role_arn, fn_arn):
    """Step Functions watcher: wait until the grace period ends, then ask Lambda to mark the check missed."""
    sfn = session.client("stepfunctions")
    definition = json.dumps({
        "Comment": "First Day: escalate a nap check nobody confirmed",
        "StartAt": "WaitForGrace",
        "States": {
            "WaitForGrace": {"Type": "Wait", "TimestampPath": "$.escalate_at", "Next": "MarkMissedIfUnconfirmed"},
            "MarkMissedIfUnconfirmed": {
                "Type": "Task", "Resource": "arn:aws:states:::lambda:invoke",
                "Parameters": {"FunctionName": fn_arn,
                               "Payload": {"type": "check_missed", "id.$": "$.id", "check_id.$": "$.check_id"}},
                "Retry": [{"ErrorEquals": ["Lambda.ServiceException", "Lambda.TooManyRequestsException",
                                           "Lambda.SdkClientException"],
                           "IntervalSeconds": 2, "MaxAttempts": 3, "BackoffRate": 2}],
                "End": True},
        },
    })
    for attempt in range(6):
        try:
            try:
                sfn.describe_state_machine(stateMachineArn=arn)
                sfn.update_state_machine(stateMachineArn=arn, definition=definition, roleArn=role_arn)
                log("state machine updated")
            except ClientError as e:
                if e.response["Error"]["Code"] != "StateMachineDoesNotExist":
                    raise
                sfn.create_state_machine(name=name, definition=definition, roleArn=role_arn, type="STANDARD")
                log("state machine created")
            return
        except ClientError as e:
            if "role" in str(e).lower() and attempt < 5:
                time.sleep(5)
                continue
            raise


def build_zip():
    if "--skip-deps" not in sys.argv or not os.path.isdir(DEPS):
        shutil.rmtree(DEPS, ignore_errors=True)
        os.makedirs(DEPS, exist_ok=True)
        log("installing strands-agents for Linux x86_64 / Python 3.12")
        subprocess.check_call([
            "uv", "pip", "install", "--quiet", "--target", DEPS,
            "--python-platform", "x86_64-manylinux2014", "--python-version", "3.12",
            "strands-agents==1.68.0",
        ])
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for base, _, files in os.walk(DEPS):
            if "__pycache__" in base:
                continue
            for f in files:
                if f.endswith(".pyc"):
                    continue
                full = os.path.join(base, f)
                rel = os.path.relpath(full, DEPS)
                if rel.startswith("boto3") or rel.startswith("botocore"):
                    continue  # provided by the Lambda runtime
                z.write(full, rel)
        app_dir = os.path.join(ROOT, "app")
        if "--placeholder" in sys.argv:
            z.writestr("handler.py", PLACEHOLDER)
        for f in ([] if "--placeholder" in sys.argv else os.listdir(app_dir)):
            if f.endswith(".py") and f != "smoke.py":
                z.write(os.path.join(app_dir, f), f)  # flat: import rules
                z.write(os.path.join(app_dir, f), f"app/{f}")  # package: from app import rules
        web = os.environ.get("FD_WEB") or os.path.join(ROOT, "web", "index.html")
        if os.path.exists(web):
            z.write(web, "web/index.html")
    data = buf.getvalue()
    log(f"zip is {len(data) / 1e6:.1f} MB")
    return data


def upload_code(data):
    bucket = BUCKET
    try:
        s3.create_bucket(Bucket=bucket, CreateBucketConfiguration={"LocationConstraint": REGION})
    except ClientError as e:
        if e.response["Error"]["Code"] not in ("BucketAlreadyOwnedByYou", "BucketAlreadyExists"):
            raise
    key = f"code/{int(time.time())}.zip"
    s3.put_object(Bucket=bucket, Key=key, Body=data)
    return {"S3Bucket": bucket, "S3Key": key}


def main():
    table_arn = ensure_table()
    fn_arn = f"arn:aws:lambda:{REGION}:{account}:function:{NAME}"

    sched_role, _ = ensure_role(
        f"{NAME}-scheduler", "scheduler.amazonaws.com",
        {"Version": "2012-10-17", "Statement": [
            {"Effect": "Allow", "Action": "lambda:InvokeFunction", "Resource": [fn_arn, fn_arn + ":*"]}]},
    )
    sm_name = f"{NAME}-check-watch"
    sm_arn = f"arn:aws:states:{REGION}:{account}:stateMachine:{sm_name}"
    sfn_role, sfn_created = ensure_role(
        f"{NAME}-states", "states.amazonaws.com",
        {"Version": "2012-10-17", "Statement": [
            {"Effect": "Allow", "Action": "lambda:InvokeFunction", "Resource": [fn_arn, fn_arn + ":*"]}]},
    )
    fn_role, created = ensure_role(
        f"{NAME}-lambda", "lambda.amazonaws.com",
        {"Version": "2012-10-17", "Statement": [
            {"Effect": "Allow", "Action": ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents"], "Resource": "*"},
            {"Effect": "Allow", "Action": ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:Query"], "Resource": table_arn},
            {"Effect": "Allow", "Action": ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream", "bedrock:Converse", "bedrock:ConverseStream"], "Resource": "*"},
            {"Effect": "Allow", "Action": "lambda:InvokeFunction", "Resource": fn_arn},
            {"Effect": "Allow", "Action": ["scheduler:CreateSchedule", "scheduler:DeleteSchedule"], "Resource": "*"},
            {"Effect": "Allow", "Action": "iam:PassRole", "Resource": sched_role},
            {"Effect": "Allow", "Action": "states:StartExecution", "Resource": sm_arn},
            {"Effect": "Allow", "Action": ["xray:PutTraceSegments", "xray:PutTelemetryRecords"], "Resource": "*"},
            {"Effect": "Allow", "Action": ["s3:PutObject", "s3:GetObject"], "Resource": f"arn:aws:s3:::{BUCKET}/records/*"},
        ]},
    )
    if created:
        log("waiting for new IAM role to propagate")
        time.sleep(10)

    if created or sfn_created:
        log("waiting for new IAM roles to propagate")
        time.sleep(10)
    ensure_state_machine(sm_name, sm_arn, sfn_role, fn_arn)

    code = upload_code(build_zip())
    env = {"Variables": {
        "TABLE_NAME": NAME, "FUNCTION_ARN": fn_arn, "SCHEDULER_ROLE_ARN": sched_role, "STATE_MACHINE_ARN": sm_arn, "GRACE_MINUTES": "2",
        "BUCKET": BUCKET, "MODEL_ID": MODEL_ID, "FAST_MODEL_ID": FAST_MODEL_ID, "DEMO_CHECK_MINUTES": "1",
        "BACKUP_MODEL_IDS": "global.anthropic.claude-sonnet-4-6,us.anthropic.claude-haiku-4-5-20251001-v1:0",
    }}
    try:
        lam.get_function(FunctionName=NAME)
        lam.update_function_code(FunctionName=NAME, **code)
        lam.get_waiter("function_updated_v2").wait(FunctionName=NAME)
        lam.update_function_configuration(FunctionName=NAME, Environment=env, Timeout=300, MemorySize=1024, Role=fn_role,
                                          TracingConfig={"Mode": "Active"})
        log("function updated")
    except ClientError as e:
        if e.response["Error"]["Code"] != "ResourceNotFoundException":
            raise
        for attempt in range(6):
            try:
                lam.create_function(
                    FunctionName=NAME, Runtime="python3.12", Architectures=["x86_64"], Role=fn_role,
                    Handler="handler.handler", Code=code, Timeout=300, MemorySize=1024, Environment=env,
                    TracingConfig={"Mode": "Active"},
                )
                break
            except ClientError as ce:
                if "role" in str(ce).lower() and attempt < 5:
                    time.sleep(5)
                    continue
                raise
        log("function created")
    lam.get_waiter("function_updated_v2").wait(FunctionName=NAME)

    try:
        url = lam.create_function_url_config(FunctionName=NAME, AuthType="NONE")["FunctionUrl"]
    except ClientError as e:
        if e.response["Error"]["Code"] != "ResourceConflictException":
            raise
        url = lam.get_function_url_config(FunctionName=NAME)["FunctionUrl"]
    for sid, kwargs in (
        ("public-url", {"Action": "lambda:InvokeFunctionUrl", "FunctionUrlAuthType": "NONE"}),
        ("public-url-invoke", {"Action": "lambda:InvokeFunction", "InvokedViaFunctionUrl": True}),
    ):
        try:
            lam.add_permission(FunctionName=NAME, StatementId=sid, Principal="*", **kwargs)
        except (ClientError, Exception) as e:  # already exists, or older boto3 without the parameter
            if "ResourceConflict" not in str(e):
                log(f"permission {sid}: {str(e)[:120]}")

    with open(os.path.join(ROOT, "infra", "outputs.json"), "w") as f:
        json.dump({"url": url, "region": REGION, "function": NAME, "table": NAME}, f, indent=2)
    log(f"LIVE: {url}")


if __name__ == "__main__":
    main()

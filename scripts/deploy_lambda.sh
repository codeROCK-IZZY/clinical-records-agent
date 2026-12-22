#!/usr/bin/env bash
# Deploy the public demo to AWS Lambda with a function URL (always-free tier: 1M requests and 400,000 GB-seconds
# a month). Creates on the first run, updates code afterwards. Needs the AWS CLI signed in.
#   FUNCTION=chartwise-demo ALERT_TOPIC=arn:aws:sns:... bash scripts/deploy_lambda.sh
set -euo pipefail
export MSYS_NO_PATHCONV=1
cd "$(dirname "$0")/.."
FN=${FUNCTION:-chartwise-demo}
ZIP=build/lambda/chartwise-lambda.zip
ROLE=$FN-role
AWS="aws --cli-read-timeout 600 --cli-connect-timeout 60"

if ! $AWS iam get-role --role-name "$ROLE" >/dev/null 2>&1; then
  $AWS iam create-role --role-name "$ROLE" --assume-role-policy-document \
    '{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"lambda.amazonaws.com"},"Action":"sts:AssumeRole"}]}' >/dev/null
  $AWS iam attach-role-policy --role-name "$ROLE" --policy-arn arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole
  echo "role created; waiting for it to propagate"; sleep 12
fi
ROLE_ARN=$($AWS iam get-role --role-name "$ROLE" --query Role.Arn --output text)

$AWS logs create-log-group --log-group-name "/aws/lambda/$FN" 2>/dev/null || true
$AWS logs put-retention-policy --log-group-name "/aws/lambda/$FN" --retention-in-days 7

# Slow or unstable connections drop a single large upload to the Lambda API. With UPLOAD_VIA_S3=1 the zip goes up in
# retried multipart chunks to a temporary bucket, which is deleted right after (a few minutes of 30 MB: $0.00).
CODE=(--zip-file "fileb://$ZIP")
if [ "${UPLOAD_VIA_S3:-}" = "1" ]; then
  ACCOUNT=$($AWS sts get-caller-identity --query Account --output text)
  BUCKET="$FN-deploy-$ACCOUNT"
  $AWS s3api create-bucket --bucket "$BUCKET" >/dev/null 2>&1 || true
  $AWS s3api put-public-access-block --bucket "$BUCKET" --public-access-block-configuration \
    BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
  $AWS s3 cp "$ZIP" "s3://$BUCKET/code.zip" --only-show-errors
  CODE=(--code "S3Bucket=$BUCKET,S3Key=code.zip")
  trap '$AWS s3 rb "s3://$BUCKET" --force >/dev/null 2>&1 && echo "temporary bucket deleted"' EXIT
fi

if $AWS lambda get-function --function-name "$FN" >/dev/null 2>&1; then
  if [ "${UPLOAD_VIA_S3:-}" = "1" ]; then
    $AWS lambda update-function-code --function-name "$FN" --s3-bucket "$BUCKET" --s3-key code.zip \
      --query LastUpdateStatus --output text
  else
    $AWS lambda update-function-code --function-name "$FN" --zip-file "fileb://$ZIP" --query LastUpdateStatus --output text
  fi
else
  SECRET=$(python -c "import secrets; print(secrets.token_urlsafe(48))")
  $AWS lambda create-function --function-name "$FN" --runtime python3.12 --architectures x86_64 \
    --handler chartwise.lambda_handler.handler --role "$ROLE_ARN" --memory-size 1024 --timeout 30 \
    "${CODE[@]}" --description "Chartwise public demo (synthetic data)" \
    --environment "Variables={CHARTWISE_SECRET=$SECRET,CHARTWISE_DEMO=1,CHARTWISE_STATELESS=1,CHARTWISE_HTTPS=1}" \
    --query State --output text
  unset SECRET
  $AWS lambda wait function-active-v2 --function-name "$FN"
  $AWS lambda create-function-url-config --function-name "$FN" --auth-type NONE --query FunctionUrl --output text
  $AWS lambda add-permission --function-name "$FN" --statement-id public-url --action lambda:InvokeFunctionUrl \
    --principal "*" --function-url-auth-type NONE >/dev/null
  # Since late 2025 a public URL also needs lambda:InvokeFunction, limited to calls that come through the URL.
  # Older AWS CLIs lack --invoked-via-function-url; boto3 >= 1.40 has it.
  if ! $AWS lambda add-permission --function-name "$FN" --statement-id public-url-invoke --action lambda:InvokeFunction \
      --principal "*" --invoked-via-function-url >/dev/null 2>&1; then
    ${PY_BOTO:-python} -c "import boto3; boto3.client('lambda').add_permission(FunctionName='$FN', StatementId='public-url-invoke', Action='lambda:InvokeFunction', Principal='*', InvokedViaFunctionUrl=True)" \
      || echo "WARNING: add the InvokeFunction permission (InvokedViaFunctionUrl=true) or the URL answers 403"
  fi
fi
$AWS lambda wait function-updated-v2 --function-name "$FN"

if [ -n "${ALERT_TOPIC:-}" ]; then
  # e-mail when a day's requests pass 20,000 (the free tier is about 33,000 a day), so abuse is noticed early
  $AWS cloudwatch put-metric-alarm --alarm-name "$FN-traffic" --namespace AWS/Lambda --metric-name Invocations \
    --dimensions Name=FunctionName,Value="$FN" --statistic Sum --period 86400 --evaluation-periods 1 \
    --threshold 20000 --comparison-operator GreaterThanThreshold --treat-missing-data notBreaching \
    --alarm-actions "$ALERT_TOPIC" --alarm-description "Chartwise demo traffic approaching the free tier"
fi
echo "url: $($AWS lambda get-function-url-config --function-name "$FN" --query FunctionUrl --output text)"

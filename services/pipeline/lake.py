import json
import os
from datetime import datetime, timezone

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
from deltalake import CommitProperties, DeltaTable, write_deltalake
from deltalake.exceptions import TableNotFoundError


def now():
    return datetime.now(timezone.utc)


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class Lake:
    bucket = "lake"

    def __init__(self):
        endpoint = os.environ["S3_ENDPOINT"]
        region = "us-east-1"
        key = os.environ["AWS_ACCESS_KEY_ID"]
        secret = os.environ["AWS_SECRET_ACCESS_KEY"]
        self.s3 = boto3.client(
            "s3", endpoint_url=endpoint, region_name=region,
            aws_access_key_id=key, aws_secret_access_key=secret,
            config=Config(s3={"addressing_style": "path"}, connect_timeout=3, read_timeout=10),
        )
        # The API runs one worker and serializes Delta writes.
        self.options = {
            "AWS_ENDPOINT_URL": endpoint, "AWS_REGION": region,
            "AWS_ACCESS_KEY_ID": key, "AWS_SECRET_ACCESS_KEY": secret,
            "AWS_ALLOW_HTTP": "true", "AWS_S3_ALLOW_UNSAFE_RENAME": "true",
            "AWS_VIRTUAL_HOSTED_STYLE_REQUEST": "false",
        }

    def uri(self, name):
        return f"s3://{self.bucket}/{name}"

    def get(self, key, default=None):
        try:
            response = self.s3.get_object(Bucket=self.bucket, Key=key)
        except ClientError as exc:
            if exc.response["Error"]["Code"] in {"NoSuchKey", "404"}:
                return default
            raise
        with response["Body"] as body:
            return json.load(body)

    def put(self, key, value):
        self.s3.put_object(
            Bucket=self.bucket, Key=key, Body=encode(value).encode("utf-8"),
            ContentType="application/json",
        )

    def keys(self, prefix):
        pages = self.s3.get_paginator("list_objects_v2").paginate(
            Bucket=self.bucket, Prefix=prefix
        )
        return [item["Key"] for page in pages for item in page.get("Contents", [])]

    def table(self, name, version=None):
        try:
            return DeltaTable(self.uri(name), version=version, storage_options=self.options)
        except TableNotFoundError:
            if version is not None:
                raise
            return None

    def write(self, name, rows, mode, source_version=None):
        metadata = (
            CommitProperties(custom_metadata={"sourceBronzeVersion": str(source_version)})
            if source_version is not None else None
        )
        write_deltalake(
            self.uri(name), rows, mode=mode, storage_options=self.options, commit_properties=metadata
        )
        return self.table(name).version()

    def replace(self, name, rows):
        current = self.table(name)
        if current is not None and current.to_pyarrow_table().equals(rows):
            return current.version()
        return self.write(name, rows, "overwrite")

    def gold(self, name, rows, source_version):
        current = self.table(name)
        if current is not None:
            latest = current.history(1)[0]
            committed = int(latest["sourceBronzeVersion"])
            if committed == source_version:
                return current.version()
            if committed > source_version:
                raise ValueError("A newer Bronze version has already produced Gold")
        return self.write(name, rows, "overwrite", source_version)

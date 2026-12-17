import json
import os
import re
import time
from uuid import uuid4

import pyarrow as pa
from confluent_kafka import Consumer, KafkaError, TopicPartition

from lake import encode


SOURCES = {
    "vin.crm.accounts": ("accounts", "C"),
    "vin.erp.orders": ("orders", "O"),
    "vin.erp.credit_requests": ("credit_requests", "R"),
}
BRONZE = "bronze/cdc"
BRONZE_SCHEMA = pa.schema([
    ("topic", pa.string()), ("partition_id", pa.int32()), ("offset_id", pa.int64()),
    ("key_id", pa.string()), ("op", pa.string()), ("after_json", pa.string()),
    ("source_ms", pa.int64()),
])
OFFSETS_KEY = "state/cdc-offsets.json"
MAX_MESSAGES = 10000


def decode_event(message):
    if message.value() is None:
        return None
    envelope = json.loads(message.value())
    key_id = json.loads(message.key() or b"{}").get("id")
    _, prefix = SOURCES[message.topic()]
    if not isinstance(key_id, str) or not re.fullmatch(rf"{prefix}-[0-9]+", key_id):
        raise ValueError("Invalid CDC key")
    operation = envelope.get("op")
    after = envelope.get("after")
    if operation not in {"r", "c", "u", "d"}:
        raise ValueError("Invalid CDC operation")
    if operation != "d" and (not isinstance(after, dict) or after.get("id") != key_id):
        raise ValueError("CDC after does not match key")
    source_ms = envelope.get("source", {}).get("ts_ms")
    if type(source_ms) is not int or source_ms <= 0:
        raise ValueError("Invalid CDC source timestamp")
    return {
        "topic": message.topic(), "partition_id": message.partition(),
        "offset_id": message.offset(), "key_id": key_id, "op": operation,
        "after_json": None if operation == "d" else encode(after), "source_ms": source_ms,
    }


def offset_key(topic, partition):
    return f"{topic}/{partition}"


def read_batch(lake, offsets):
    consumer = Consumer({
        "bootstrap.servers": os.environ["KAFKA_BOOTSTRAP"],
        "group.id": f"pipeline-{uuid4()}",
        "enable.auto.commit": False, "auto.offset.reset": "error",
        "enable.partition.eof": True,
    })
    rows = []
    rejected = 0
    try:
        metadata = consumer.list_topics(timeout=8)
        assignments = []
        stops = {}
        for topic in SOURCES:
            info = metadata.topics.get(topic)
            if info is None:
                continue
            if info.error:
                raise RuntimeError(f"Kafka metadata unavailable for {topic}")
            for partition in info.partitions:
                item = TopicPartition(topic, partition)
                low, high = consumer.get_watermark_offsets(item, timeout=5)
                key = offset_key(topic, partition)
                start = offsets[key] + 1 if key in offsets else low
                if start < low or start > high:
                    raise RuntimeError(f"Kafka offsets changed for {key}; CDC replay is required")
                if start < high:
                    assignments.append(TopicPartition(topic, partition, start))
                    stops[key] = high
        if not assignments:
            return rows, rejected
        consumer.assign(assignments)
        deadline = time.monotonic() + 10
        for _ in range(MAX_MESSAGES):
            if not stops or time.monotonic() >= deadline:
                break
            message = consumer.poll(0.5)
            if message is None:
                continue
            topic, partition, offset = message.topic(), message.partition(), message.offset()
            key = offset_key(topic, partition)
            if message.error():
                if message.error().code() != KafkaError._PARTITION_EOF:
                    raise RuntimeError(str(message.error()))
                if key in stops and offset >= stops[key]:
                    stops.pop(key)
                continue
            if key not in stops:
                continue
            if offset < stops[key]:
                try:
                    row = decode_event(message)
                except (ValueError, AttributeError, TypeError):
                    rejected += 1
                    lake.put(f"quarantine/cdc/{topic}/{partition}-{offset}.json", {
                        "topic": topic, "partition": partition, "offset": offset,
                        "reason": "invalid CDC envelope",
                        "key": (message.key() or b"").decode("utf-8", errors="replace"),
                        "event": message.value().decode("utf-8", errors="replace"),
                    })
                else:
                    if row is not None:
                        rows.append(row)
                offsets[key] = offset
            if offset >= stops[key] - 1:
                stops.pop(key)
                consumer.pause([TopicPartition(topic, partition)])
    finally:
        consumer.close()
    return rows, rejected


def ingest(lake):
    offsets = lake.get(OFFSETS_KEY, {})
    original = offsets.copy()
    table = lake.table(BRONZE)
    version = None
    if table is not None:
        version = table.version()
        # Recover offsets from Delta if the previous write committed before its checkpoint.
        columns = ["topic", "partition_id", "offset_id"]
        for row in table.to_pyarrow_table(columns=columns).to_pylist():
            key = offset_key(row["topic"], row["partition_id"])
            offsets[key] = max(row["offset_id"], offsets.get(key, -1))
    rows, rejected = read_batch(lake, offsets)
    if rows:
        version = lake.write(BRONZE, pa.Table.from_pylist(rows, schema=BRONZE_SCHEMA), "append")
    if offsets != original:
        lake.put(OFFSETS_KEY, offsets)
    return version, len(rows), rejected

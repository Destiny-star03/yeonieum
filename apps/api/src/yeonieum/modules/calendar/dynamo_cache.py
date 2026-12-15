"""Store one complete official calendar cache bucket per DynamoDB item."""

import json

from botocore.exceptions import BotoCoreError, ClientError

MAX_PAYLOAD = 350 * 1024


class CacheUnavailable(RuntimeError):
    pass


class DynamoCalendarCache:
    def __init__(self, client, table):
        self.client, self.table = client, table

    @staticmethod
    def key(source, bucket):
        return {"cache_key": {"S": f"{source}#{bucket}"}}

    def load(self, source, bucket):
        try:
            response = self.client.get_item(
                TableName=self.table, Key=self.key(source, bucket), ConsistentRead=True
            )
        except (BotoCoreError, ClientError) as error:
            raise CacheUnavailable from error
        item = response.get("Item")
        return json.loads(item["payload"]["S"]) if item else None

    def save(self, source, bucket, at, items, previous, error):
        def payload(events, success, failure):
            return json.dumps(
                {
                    "bucket": bucket,
                    "last_attempt": at,
                    "last_success": success,
                    "last_error": failure,
                    "item_count": len(events),
                    "events": events,
                },
                ensure_ascii=False,
                separators=(",", ":"),
            )

        last_good = previous or {"events": [], "last_success": None}
        current = payload(items, at, "") if items is not None else ""
        if not current or len(current.encode()) > MAX_PAYLOAD:
            current = payload(
                last_good["events"],
                last_good["last_success"],
                error or "공식 일정이 저장 한도를 초과했습니다.",
            )
        try:
            self.client.put_item(
                TableName=self.table,
                Item={**self.key(source, bucket), "updated": {"S": at}, "payload": {"S": current}},
                ConditionExpression="attribute_not_exists(#updated) OR #updated < :at",
                ExpressionAttributeNames={"#updated": "updated"},
                ExpressionAttributeValues={":at": {"S": at}},
            )
        except ClientError as error:
            if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise CacheUnavailable from error
        except BotoCoreError as error:
            raise CacheUnavailable from error

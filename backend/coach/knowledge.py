"""The Holiday Helper knowledge store.

This is deliberately not a vector database. One deployment has at most five recipient profiles
and a handful of retailer adapters, so exact reads are faster, cheaper and easier to isolate than
semantic retrieval. The same JSON document is shared by the orchestrator and every recipient agent.

Local development stores one file per user. The CloudFormation stack uses a DynamoDB table and
passes its name in COACH_KNOWLEDGE_TABLE. Both implementations have the same small interface.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any, Protocol

from .schemas import Integration, KnowledgeState, ShopperMemory

DEFAULT_INTEGRATIONS: list[dict[str, Any]] = [
    {
        "id": "amazon",
        "name": "Amazon",
        "domains": ["amazon.com"],
        "query_prefix": "site:amazon.com/dp",
        "product_path_hints": ["/dp/", "/gp/product/"],
        "skill": "Good for broad availability and recognizable brands. Search for a specific interest, not a generic gift.",
        "built_in": True,
    },
    {
        "id": "target",
        "name": "Target",
        "domains": ["target.com"],
        "query_prefix": "site:target.com/p",
        "product_path_hints": ["/p/"],
        "skill": "Good for home, kitchen, toys, games and everyday gifts. Use the person's style and hints.",
        "built_in": True,
    },
    {
        "id": "walmart",
        "name": "Walmart",
        "domains": ["walmart.com"],
        "query_prefix": "site:walmart.com/ip",
        "product_path_hints": ["/ip/"],
        "skill": "Good for practical gifts and value. Prefer products that match a stated interest or brand.",
        "built_in": True,
    },
    {
        "id": "etsy",
        "name": "Etsy",
        "domains": ["etsy.com"],
        "query_prefix": "site:etsy.com/listing",
        "product_path_hints": ["/listing/"],
        "skill": "Good for handmade and personalized gifts. Include the recipient's interest in the query.",
        "built_in": True,
    },
]


def default_state() -> KnowledgeState:
    return KnowledgeState(integrations=[Integration.model_validate(i) for i in DEFAULT_INTEGRATIONS])


class KnowledgeStore(Protocol):
    backend: str

    def load(self, user_id: str) -> KnowledgeState: ...

    def save(self, user_id: str, state: KnowledgeState) -> None: ...

    def load_shopper(self, user_id: str, recipient_id: str) -> ShopperMemory | None: ...

    def save_shopper(self, user_id: str, memory: ShopperMemory) -> None: ...

    def delete_shopper(self, user_id: str, recipient_id: str) -> None: ...


def shopper_key(user_id: str, recipient_id: str) -> str:
    """Shopper memory lives beside the user's item. '#' cannot appear in a user id."""
    return f"{user_id}#shopper#{recipient_id}"


class LocalKnowledgeStore:
    """One JSON file per user, written atomically. Used on a laptop and in tests."""

    backend = "local"

    def __init__(self, directory: Path) -> None:
        self.directory = Path(directory)

    def path(self, user_id: str) -> Path:
        return self.directory / f"{user_id}.knowledge.json"

    def load(self, user_id: str) -> KnowledgeState:
        path = self.path(user_id)
        if not path.exists():
            return default_state()
        try:
            state = KnowledgeState.model_validate_json(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return default_state()
        if not state.integrations:
            state.integrations = default_state().integrations
        return state

    def save(self, user_id: str, state: KnowledgeState) -> None:
        self._write(self.path(user_id), state.model_dump_json(indent=2), user_id)

    def shopper_path(self, user_id: str, recipient_id: str) -> Path:
        return self.directory / f"{user_id}.shopper.{recipient_id}.json"

    def load_shopper(self, user_id: str, recipient_id: str) -> ShopperMemory | None:
        path = self.shopper_path(user_id, recipient_id)
        if not path.exists():
            return None
        try:
            return ShopperMemory.model_validate_json(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def save_shopper(self, user_id: str, memory: ShopperMemory) -> None:
        self._write(self.shopper_path(user_id, memory.recipient_id), memory.model_dump_json(), user_id)

    def delete_shopper(self, user_id: str, recipient_id: str) -> None:
        try:
            self.shopper_path(user_id, recipient_id).unlink()
        except FileNotFoundError:
            pass

    def _write(self, target: Path, payload: str, user_id: str) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=f".{user_id}-", suffix=".tmp", dir=self.directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
            os.replace(tmp_name, target)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise


class DynamoDBKnowledgeStore:
    """The hosted store: one small JSON item per signed-in user."""

    backend = "dynamodb"

    def __init__(self, table_name: str, region: str) -> None:
        import boto3

        self.table_name = table_name
        self._client = boto3.client("dynamodb", region_name=region)

    def load(self, user_id: str) -> KnowledgeState:
        response = self._client.get_item(
            TableName=self.table_name, Key={"user_id": {"S": user_id}}, ConsistentRead=True
        )
        raw = response.get("Item", {}).get("state", {}).get("S")
        if not raw:
            return default_state()
        try:
            state = KnowledgeState.model_validate_json(raw)
        except ValueError:
            return default_state()
        if not state.integrations:
            state.integrations = default_state().integrations
        return state

    def save(self, user_id: str, state: KnowledgeState) -> None:
        self._client.put_item(
            TableName=self.table_name,
            Item={"user_id": {"S": user_id}, "state": {"S": state.model_dump_json()}},
        )

    def load_shopper(self, user_id: str, recipient_id: str) -> ShopperMemory | None:
        response = self._client.get_item(
            TableName=self.table_name,
            Key={"user_id": {"S": shopper_key(user_id, recipient_id)}},
            ConsistentRead=True,
        )
        raw = response.get("Item", {}).get("state", {}).get("S")
        if not raw:
            return None
        try:
            return ShopperMemory.model_validate_json(raw)
        except ValueError:
            return None

    def save_shopper(self, user_id: str, memory: ShopperMemory) -> None:
        self._client.put_item(
            TableName=self.table_name,
            Item={
                "user_id": {"S": shopper_key(user_id, memory.recipient_id)},
                "state": {"S": memory.model_dump_json()},
            },
        )

    def delete_shopper(self, user_id: str, recipient_id: str) -> None:
        self._client.delete_item(
            TableName=self.table_name, Key={"user_id": {"S": shopper_key(user_id, recipient_id)}}
        )


def make_store(settings: Any) -> KnowledgeStore:
    if settings.knowledge_backend == "dynamodb":
        if not settings.knowledge_table:
            raise ValueError("COACH_KNOWLEDGE=dynamodb needs COACH_KNOWLEDGE_TABLE")
        return DynamoDBKnowledgeStore(settings.knowledge_table, settings.aws_region)
    return LocalKnowledgeStore(settings.data_dir)
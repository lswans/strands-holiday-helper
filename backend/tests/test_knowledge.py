import json

import pytest
from pydantic import ValidationError

from coach.knowledge import DynamoDBKnowledgeStore, LocalKnowledgeStore, default_state
from coach.schemas import RecipientInput, RecipientsPayload


def test_local_store_creates_defaults_and_round_trips(tmp_path):
    store = LocalKnowledgeStore(tmp_path)
    state = store.load("local-user")
    assert [i.id for i in state.integrations] == ["amazon", "target", "walmart", "etsy"]
    assert state.recipients == []
    store.save("local-user", state)
    assert json.loads((tmp_path / "local-user.knowledge.json").read_text())["integrations"][0]["id"] == "amazon"
    assert store.load("local-user").model_dump() == state.model_dump()


class FakeDynamo:
    def __init__(self):
        self.items = {}

    def get_item(self, **kwargs):
        key = kwargs["Key"]["user_id"]["S"]
        return {"Item": self.items[key]} if key in self.items else {}

    def put_item(self, **kwargs):
        self.items[kwargs["Item"]["user_id"]["S"]] = kwargs["Item"]

    def delete_item(self, **kwargs):
        self.items.pop(kwargs["Key"]["user_id"]["S"], None)


def test_dynamodb_store_uses_one_json_item_per_user():
    store = DynamoDBKnowledgeStore.__new__(DynamoDBKnowledgeStore)
    store.table_name = "test"
    store._client = FakeDynamo()
    state = default_state()
    store.save("u-test", state)
    assert store._client.items["u-test"]["user_id"] == {"S": "u-test"}
    assert store.load("u-test").model_dump() == state.model_dump()


def test_payload_rejects_more_than_five_people():
    people = [RecipientInput(name=f"Person {n}") for n in range(6)]
    with pytest.raises(ValidationError):
        RecipientsPayload(recipients=people)

def test_shopper_memory_round_trips_locally(tmp_path):
    from coach.schemas import ShopperMemory

    store = LocalKnowledgeStore(tmp_path)
    assert store.load_shopper("local-user", "r-maya") is None
    memory = ShopperMemory(recipient_id="r-maya", notes="Budget $30",
                           messages=[{"role": "user", "content": [{"text": "hi"}]}])
    store.save_shopper("local-user", memory)
    assert store.load_shopper("local-user", "r-maya") == memory
    store.delete_shopper("local-user", "r-maya")
    assert store.load_shopper("local-user", "r-maya") is None


def test_dynamodb_keeps_shopper_memory_in_its_own_item():
    from coach.schemas import ShopperMemory

    store = DynamoDBKnowledgeStore.__new__(DynamoDBKnowledgeStore)
    store.table_name = "test"
    store._client = FakeDynamo()
    memory = ShopperMemory(recipient_id="r-maya", notes="Budget $30")
    store.save_shopper("u-test", memory)
    assert "u-test#shopper#r-maya" in store._client.items
    assert store.load_shopper("u-test", "r-maya") == memory
    store.delete_shopper("u-test", "r-maya")
    assert store.load_shopper("u-test", "r-maya") is None

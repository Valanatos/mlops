"""Control arm only for a loopback runner. No switch is exposed by the deployed API."""
import os
from nimbus import agent
from .mixed import noise, mix

if os.getenv("RECOVER_SPACE") != "bench" or os.getenv("PG_DESK"):
    raise RuntimeError("benchmark subprocess required")

# Only this fixed, synthetic input set can skip the topic decision.
questions = frozenset(noise + mix[:4])
classify = agent.classify

def fixed_mix(text, tenant, previous=None):
    if text in questions:
        return dict(decision="allow",reason="control",score=None,version="control-fixed-mix")
    return classify(text, tenant, previous)

agent.classify = fixed_mix
agent.TOPIC = dict(agent.TOPIC, version="control-fixed-mix")
# The largest batch is 10 messages from a single user. Preserve all token, queue,
# authorization, output, confirmation and tenant checks in both arms.
agent.budget.rules = dict(agent.budget.rules, message=((20, 20), (80, 20)))
api = agent.api

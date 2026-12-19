"""Tests are hermetic: never call a live provider, whatever the developer's .env says.
(load_dotenv never overrides an existing environment variable, so this wins.) Provider paths are tested with
injected fake clients and labelled SIMULATED."""
import os

os.environ["FRAMEWISE_BEDROCK_ENABLED"] = "0"

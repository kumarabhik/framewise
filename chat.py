"""
Framewise Claude Chat — type prompts, get Claude Opus responses via Bedrock.
Run:  python chat.py
Type 'exit' or 'quit' to stop.
"""
import json
import os
import sys
import boto3
from dotenv import load_dotenv

load_dotenv()

REGION = os.getenv("AWS_REGION", "us-east-1")
PROFILE = os.getenv("AWS_PROFILE", "framewise")
MODEL_ID = os.getenv("FRAMEWISE_BEDROCK_MODEL_ID", "us.anthropic.claude-opus-4-5-20251101-v1:0")

SYSTEM_PROMPT = (
    "You are Framewise, an AI eyewear recommendation assistant for Lenskart. "
    "Help shoppers find the perfect frames based on their face shape, style preferences, "
    "prescription needs, and budget. Be concise, friendly, and helpful."
)

def get_client():
    session = boto3.Session(profile_name=PROFILE, region_name=REGION)
    return session.client("bedrock-runtime")

def chat(client, history: list, user_msg: str) -> str:
    history.append({"role": "user", "content": user_msg})
    body = {
        "anthropic_version": "bedrock-2023-05-31",
        "max_tokens": 1024,
        "system": SYSTEM_PROMPT,
        "messages": history,
    }
    resp = client.invoke_model(
        modelId=MODEL_ID,
        body=json.dumps(body),
        contentType="application/json",
        accept="application/json",
    )
    result = json.loads(resp["body"].read())
    reply = result["content"][0]["text"]
    history.append({"role": "assistant", "content": reply})
    return reply

def main():
    print(f"Framewise Claude Chat")
    print(f"Model : {MODEL_ID}")
    print(f"Region: {REGION}  Profile: {PROFILE}")
    print("Type your message and press Enter. Type 'exit' to quit.\n")

    try:
        client = get_client()
    except Exception as e:
        print(f"Failed to connect to Bedrock: {e}", file=sys.stderr)
        sys.exit(1)

    history = []
    while True:
        try:
            user_input = input("You: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nBye!")
            break
        if not user_input:
            continue
        if user_input.lower() in ("exit", "quit"):
            print("Bye!")
            break
        try:
            reply = chat(client, history, user_input)
            print(f"\nClaude: {reply}\n")
        except Exception as e:
            print(f"Error: {e}", file=sys.stderr)

if __name__ == "__main__":
    main()

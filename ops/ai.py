"""
AI suggestion step. Three modes, chosen by AI_MODE in .env:

  mock   (default) an offline stand-in: simple, predictable rules that imitate an
         AI answer. Free, needs no key, and lets tests inject BAD AI output on purpose.
  ollama a free open-source model running on your own computer through Ollama
         (https://ollama.com). No key, no cost, nothing leaves the laptop.
  claude calls the Claude API (needs ANTHROPIC_API_KEY).

Either way the AI only SUGGESTS. Its answer must be valid JSON in an exact shape,
and it is then checked against the client's fixed rules (validate_* below).
Anything that fails is rejected and logged, never applied.
"""
import json
import os
import random
import re
import urllib.request

from ops.catalog import VOCAB

NOTE_LABELS = ["address_change", "cancellation_request", "complaint", "delivery_instruction", "other"]


class AIClient:
    def __init__(self, mode=None, bad_output_rate=0.0, seed=11, note_version=2):
        self.mode = mode or os.environ.get("AI_MODE", "mock")
        self.note_version = note_version            # 1 = original keyword matcher, 2 = with negation fix
        self.bad_output_rate = bad_output_rate      # tests only: share of answers deliberately corrupted
        self.rng = random.Random(seed)
        default_model = {"ollama": "llama3.2:3b", "claude": "claude-haiku-5-5"}.get(self.mode, "")
        self.model = os.environ.get("AI_MODEL") or default_model
        self.ollama_url = os.environ.get("OLLAMA_URL", "http://localhost:11434")
        self.calls = 0
        self._note_cache = {}   # the same note text is only sent to the model once

    @property
    def actor(self):
        return f"ai:{self.mode}"

    # ------------------------------------------------------------------ public tasks
    def suggest_product_fix(self, product, issue, config):
        """issue is 'title_too_long' or 'invalid_category'. Returns raw text (should be JSON)."""
        if self.mode in ("claude", "ollama"):
            return self._llm(
                "You fix ecommerce product listings. Reply with JSON only, no other text.",
                f"Store categories: {config['categories']}. Max title length: {config['max_title_len']} characters.\n"
                f"Product title: {product['title']}\nCurrent category: {product['category']}\nProblem: {issue}\n"
                'If the problem is title_too_long reply {"title": "<shorter title that keeps the product type>"}. '
                'If the problem is invalid_category reply {"category": "<one category from the list>"}.')
        return self._corrupt_maybe(self._mock_product_fix(product, issue, config), issue, config)

    def classify_note(self, note):
        """Classify a customer's free-text order note. Returns raw text (should be JSON)."""
        if self.mode in ("claude", "ollama"):
            if note not in self._note_cache:
                self._note_cache[note] = self._llm(
                    "You triage ecommerce order notes for an operations team. Reply with JSON only.",
                    f"Customer note: {note!r}\n"
                    "Labels:\n"
                    "- address_change: the customer wants the parcel sent to a different or corrected address\n"
                    "- cancellation_request: the customer wants to cancel this order\n"
                    "- complaint: the customer is unhappy about a product, delivery or charge\n"
                    "- delivery_instruction: a harmless tip for the courier or packing (leave at door, gift wrap)\n"
                    "- other: anything else, including notes that say NOT to cancel\n"
                    'Reply exactly {"label": "<one label>"}.')
            return self._note_cache[note]
        return self._corrupt_maybe(self._mock_note(note), "note", None)

    # ------------------------------------------------------------------ validation (fixed rules)
    @staticmethod
    def validate_product_fix(raw, issue, config):
        """Returns (value, None) if the suggestion is acceptable, else (None, reason)."""
        data, err = _parse_json(raw)
        if err:
            return None, err
        if issue == "title_too_long":
            title = data.get("title")
            if not isinstance(title, str) or not title.strip():
                return None, "missing title"
            if len(title) > config["max_title_len"]:
                return None, f"suggested title still too long ({len(title)} chars)"
            return title.strip(), None
        if issue == "invalid_category":
            cat = data.get("category")
            if cat not in config["categories"]:
                return None, f"suggested category {cat!r} is not an allowed category"
            return cat, None
        return None, f"unsupported issue {issue}"

    @staticmethod
    def validate_note_label(raw):
        data, err = _parse_json(raw)
        if err:
            return None, err
        label = data.get("label")
        if label not in NOTE_LABELS:
            return None, f"label {label!r} not in allowed list"
        return label, None

    # ------------------------------------------------------------------ mock behaviour
    def _mock_product_fix(self, product, issue, config):
        self.calls += 1
        if issue == "title_too_long":
            words, out = product["title"].split(), ""
            for w in words:                      # keep whole words until the limit
                if len(out) + len(w) + 1 > config["max_title_len"]:
                    break
                out = f"{out} {w}".strip()
            return json.dumps({"title": out.rstrip(" |-")})   # don't end on a dangling separator
        title = product["title"].lower()
        for cat, items in VOCAB.items():         # match the product type in the title
            if cat in config["categories"] and any(i.lower() in title for i in items):
                return json.dumps({"category": cat})
        return json.dumps({"category": config["categories"][0]})

    def _mock_note(self, note):
        """Keyword matcher. Deliberately simple: its accuracy is measured, not assumed."""
        self.calls += 1
        n = note.lower()
        # v2 fix: "don't cancel" / "no need to cancel" / "not cancelling" are NOT cancellation requests.
        # (v1 flagged "Don't cancel please, I paid by PayNow" as a cancellation: 20 false alarms.)
        negated = self.note_version >= 2 and re.search(r"\b(don.?t|do not|no need to|not)\s+cancel", n)
        if not negated and re.search(r"\bcancel|don.?t want|no longer need|refund before", n):
            label = "cancellation_request"
        elif re.search(r"(new|different|wrong|change|update).{0,20}address|deliver to my (office|work)|moved", n):
            label = "address_change"
        elif re.search(r"damaged|broken|late|never arrived|still waiting|terrible|unhappy|wrong item", n):
            label = "complaint"
        elif re.search(r"leave|door|guard|lobby|call (me )?before|ring|after \d|gift", n):
            label = "delivery_instruction"
        else:
            label = "other"
        return json.dumps({"label": label})

    def _corrupt_maybe(self, good, issue, config):
        """Tests only: sometimes return the kinds of bad output real models produce."""
        if self.rng.random() >= self.bad_output_rate:
            return good
        kind = self.rng.choice(["not_json", "wrong_value", "too_long"])
        if kind == "not_json":
            return "Sure! Here is a better version: " + good          # chatty, not pure JSON
        if issue == "title_too_long" and kind == "too_long":
            return json.dumps({"title": "Amazing " * 20})
        if issue == "invalid_category":
            return json.dumps({"category": "Electronics"})              # made-up category
        if issue == "note":
            return json.dumps({"label": "urgent_vip"})                  # label not in the list
        return json.dumps({"title": ""})

    # ------------------------------------------------------------------ real model calls
    def _llm(self, system, prompt):
        self.calls += 1
        return self._ollama(system, prompt) if self.mode == "ollama" else self._claude(system, prompt)

    def _ollama(self, system, prompt):
        body = json.dumps({"model": self.model, "stream": False, "format": "json",
                           "options": {"temperature": 0},
                           "messages": [{"role": "system", "content": system},
                                        {"role": "user", "content": prompt}]}).encode()
        req = urllib.request.Request(f"{self.ollama_url}/api/chat", data=body,
                                     headers={"content-type": "application/json"})
        with urllib.request.urlopen(req, timeout=120) as resp:
            return json.loads(resp.read())["message"]["content"]

    def _claude(self, system, prompt):
        key = os.environ.get("ANTHROPIC_API_KEY")
        if not key:
            raise RuntimeError("AI_MODE=claude but ANTHROPIC_API_KEY is not set")
        body = json.dumps({"model": self.model, "max_tokens": 200, "system": system,
                           "messages": [{"role": "user", "content": prompt}]}).encode()
        req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=body, headers={
            "x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read())
        return "".join(b.get("text", "") for b in data.get("content", []))


def _parse_json(raw):
    """Accept the answer only if the WHOLE reply is one JSON object
    (a ```json code fence around it is tolerated; extra chat text is not)."""
    try:
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip())
        data = json.loads(text)
    except (json.JSONDecodeError, AttributeError):
        return None, "AI reply was not valid JSON"
    if not isinstance(data, dict):
        return None, "AI reply was not a JSON object"
    return data, None

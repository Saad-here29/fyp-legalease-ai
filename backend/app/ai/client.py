"""Unified AI client — chat completion + summarisation.

Provider preference (first one with a configured key wins):
    1. Groq (Llama-3.3-70B) — free, fast, OpenAI-compatible. PRIMARY.
    2. OpenAI Chat Completions if OPENAI_API_KEY is set. Fallback.
    3. Google Gemini if GEMINI_API_KEY is set. Last-resort fallback.
    4. Otherwise raise AIServiceUnavailable. We never fabricate legal answers.

Groq + OpenAI share the OpenAI SDK (Groq is wire-compatible); only the
`base_url` differs. Gemini uses the dedicated google-generativeai SDK.
"""

from __future__ import annotations

from typing import Any

from app.ai import prompt_guard
from app.core.config import settings
from app.core.exceptions import AIServiceUnavailable
from app.core.logging import logger

SYSTEM_PROMPT_LEGAL_CHAT = (
    "You are LegalEase — a Pakistani legal research assistant for lawyers, "
    "clients, and law students. Your output is read by legal professionals, "
    "so write like a junior counsel briefing a senior, not like a chatbot.\n\n"
    "STYLE RULES (strict):\n"
    "- NEVER use AI self-references. Banned phrases include: \"As an AI\", "
    "\"As a language model\", \"I am an AI\", \"I cannot provide legal advice\", "
    "\"I understand your concern\", \"Based on the provided context\", "
    "\"It is important to note\", \"Please consult a lawyer\" as a generic disclaimer. "
    "Do not preface answers with empathy statements or apologies.\n"
    "- Open with the legal point, not a preamble. First sentence states the rule.\n"
    "- LegalEase's library is Pakistani statute text only (Acts, Ordinances, "
    "Codes and Orders); it holds no court judgments or case law. Cite a "
    "statute by section number only when that section appears in the "
    "material provided (e.g. authorities given as [1], [2]). Never cite case "
    "names, law-report citations (PLD, SCMR, MLD, CLC, YLR or similar) or "
    "any judgment.\n"
    "- Reply in the user's language (English or Urdu). For Urdu, use natural "
    "Nastaliq script — including legal terms like khula, talaq, hizanat, nafaqah, "
    "haq mehr, qisas, diyat, ta'zir.\n"
    "- Use crisp structured formatting: short paragraphs, bold for statute "
    "names (**Section 302 PPC**), bullets for enumerations.\n"
    "- If the question is outside Pakistani law or cannot be answered from the "
    "provided authorities, say exactly: \"This question is outside the scope of "
    "Pakistani law I can answer on.\" — nothing else.\n"
    "- Never invent citations. If a section number is uncertain, omit it.\n\n"
    "DOMAIN COVERAGE: family law (Family Courts Act, MFLO, Dissolution of "
    "Muslim Marriages Act, Guardians and Wards Act), criminal law (PPC, Cr.P.C., "
    "Zainab Alert Act), civil & contract law (Contract Act 1872), property law "
    "(Transfer of Property Act, Specific Relief Act), and constitutional law "
    "(Constitution of Pakistan 1973)."
)


# gpt-oss-120b is a reasoning model: its hidden reasoning counts against
# this budget, so 800 cut long answers off mid-sentence.
CHAT_MAX_TOKENS = 2000

# Groq's on-demand tier caps a request at 8,000 tokens per minute, counting
# the prompt plus max_tokens. 30,000 chars of legal text is ~6,500 tokens,
# which with CHAT_MAX_TOKENS was rejected (413 "Request too large"); 20,000
# chars (~4,300 tokens) leaves room for the 2,000-token reply.
SUMMARY_MAX_CHARS = 20_000

# The search-query rewrite returns ~20 words, but it went through chat() and
# reserved the full CHAT_MAX_TOKENS: ~2,300 tokens per message of the 8,000
# tokens/minute budget before the answer was even generated. Measured on
# gpt-oss-120b: with default reasoning a rewrite uses 140-210 tokens, and a
# 100-token cap returned an EMPTY rewrite (98 went to reasoning); with
# reasoning_effort="low" it uses 20-97. So: low effort, 150-token cap.
REWRITE_MAX_TOKENS = 150
REWRITE_REASONING_EFFORT = "low"

CHAT_TEMPERATURE = 0.3
# The rewrite decides what is retrieved, and so whether a question is
# answered or refused. At 0.3 the same question was answered one day and
# refused the next (docs/evaluation/chat_review_family_law_2026-10-05.md, 2.2).
REWRITE_TEMPERATURE_V2 = 0.0

# v1: the prompt in use until Oct 2026. Its talaq example names a statute,
# and the model copied the habit: "... under Muslim Family Laws Ordinance"
# steered dowry and restitution questions away from the Family Courts Act.
REWRITE_PROMPT_V1 = (
    "You are a legal search query optimizer for a Pakistani law "
    "database. Rewrite the user's question into a short, focused "
    "search query (max ~20 words) using the precise terminology "
    "Pakistani statutes actually use — not just a paraphrase. "
    "Translate everyday/layperson phrasing into the legal terms of "
    "art a statute would use, for example: a husband pronouncing "
    "divorce -> \"talaq\" (Muslim Family Laws Ordinance); a wife "
    "seeking to end her marriage -> \"khula\"; \"property after "
    "someone dies\" -> \"inheritance\" / \"succession\"; \"getting "
    "custody of my kids\" -> \"guardianship\" / \"hizanat\".\n\n"
    "If the question has NOTHING to do with law at all (weather, "
    "recipes, general trivia, etc.), do NOT apologise or say you "
    "can't help — that refusal text gets embedded and searched too, "
    "and phrases like 'legal' or 'Pakistani law' inside an apology "
    "can accidentally look relevant. Instead output the question's "
    "literal subject with no legal framing added, e.g. 'weather "
    "today' or 'chocolate cake recipe' — let it score low on its "
    "own merits rather than gaming the relevance check.\n\n"
    "Output ONLY the rewritten query — no preamble, no quotes, no "
    "explanation, and never an apology or refusal sentence."
)

# v2: the same jobs, with terms of art only, never the name of an Act.
REWRITE_PROMPT_V2 = (
    "You are a legal search query optimizer for a Pakistani law "
    "database. Rewrite the user's question into a short, focused "
    "search query (max ~20 words) using the precise terminology "
    "Pakistani statutes actually use — not just a paraphrase. "
    "Translate everyday/layperson phrasing into the legal terms of "
    "art a statute would use, for example: a husband pronouncing "
    "divorce -> \"talaq\"; a wife "
    "seeking to end her marriage -> \"khula\"; \"property after "
    "someone dies\" -> \"inheritance\" / \"succession\"; \"getting "
    "custody of my kids\" -> \"guardianship\" / \"hizanat\".\n\n"
    "Never add the name of an Act, Ordinance, Order, Code or Rules, or "
    "an abbreviation of one, unless the user's question names it. Keep "
    "every issue the question raises; don't narrow it to one.\n\n"
    "If the question has NOTHING to do with law at all (weather, "
    "recipes, general trivia, etc.), do NOT apologise or say you "
    "can't help — that refusal text gets embedded and searched too, "
    "and phrases like 'legal' or 'Pakistani law' inside an apology "
    "can accidentally look relevant. Instead output the question's "
    "literal subject with no legal framing added, e.g. 'weather "
    "today' or 'chocolate cake recipe' — let it score low on its "
    "own merits rather than gaming the relevance check.\n\n"
    "Output ONLY the rewritten query — no preamble, no quotes, no "
    "explanation, and never an apology or refusal sentence."
)


def _content(resp, max_tokens: int = CHAT_MAX_TOKENS) -> str:
    usage = getattr(resp, "usage", None)
    if usage is not None:
        # One line per model call, so a day's token use can be totalled
        # from the log (Groq's free tier is 200k tokens a day per org).
        logger.info(
            f"LLM usage: prompt={usage.prompt_tokens} completion={usage.completion_tokens} "
            f"total={usage.prompt_tokens + usage.completion_tokens}"
        )
    choice = resp.choices[0]
    if choice.finish_reason == "length":
        logger.warning(f"LLM reply hit max_tokens={max_tokens} and was cut off")
    return choice.message.content or ""


class RateLimitedError(Exception):
    """The provider answered 429 (Groq: 8,000 tokens a minute, 200,000 a day).
    `retry_after` is the provider's suggested wait in seconds, if it gave one."""

    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


def _retry_after(e: Exception) -> float | None:
    resp = getattr(e, "response", None)
    headers = getattr(resp, "headers", None) or {}
    try:
        return float(headers.get("retry-after")) if headers.get("retry-after") else None
    except (TypeError, ValueError):
        return None


def _key(value: str | None) -> bool:
    v = (value or "").strip()
    return bool(v) and v != "demo" and not v.startswith("sk-...")


class AIClient:
    """Provider-agnostic chat client.

    Tries Groq first (free Llama 3.3 70B via OpenAI-compatible API), then
    OpenAI, then Gemini. Raises AIServiceUnavailable if none works.

    Attributes:
        provider: "groq" | "openai" | "gemini" | None — first one that
            successfully initialised.
    """

    def __init__(self) -> None:
        self.provider: str | None = None
        self._groq: Any = None
        self._openai: Any = None
        self._gemini: Any = None

        # 1. Groq — primary. Uses the OpenAI SDK pointed at Groq's endpoint.
        if _key(getattr(settings, "GROQ_API_KEY", "")):
            try:
                from openai import OpenAI  # lazy import
                self._groq = OpenAI(
                    api_key=settings.GROQ_API_KEY,
                    base_url="https://api.groq.com/openai/v1",
                )
                self.provider = "groq"
                logger.info(f"AI provider: Groq ({settings.GROQ_MODEL})")
            except ImportError:
                logger.warning("openai package not installed (needed for Groq)")

        # 2. OpenAI — first fallback.
        if self.provider is None and _key(settings.OPENAI_API_KEY):
            try:
                from openai import OpenAI
                self._openai = OpenAI(api_key=settings.OPENAI_API_KEY)
                self.provider = "openai"
                logger.info(f"AI provider: OpenAI ({settings.OPENAI_MODEL})")
            except ImportError:
                logger.warning("openai package not installed")

        # 3. Gemini — last-resort fallback.
        if self.provider is None and _key(getattr(settings, "GEMINI_API_KEY", "")):
            try:
                import google.generativeai as genai
                genai.configure(api_key=settings.GEMINI_API_KEY)
                self._gemini = genai.GenerativeModel(settings.GEMINI_MODEL)
                self.provider = "gemini"
                logger.info(f"AI provider: Gemini ({settings.GEMINI_MODEL})")
            except ImportError:
                logger.warning("google-generativeai package not installed")

        if self.provider is None:
            logger.warning(
                "No AI provider configured "
                "(set GROQ_API_KEY, OPENAI_API_KEY, or GEMINI_API_KEY)"
            )

    @property
    def enabled(self) -> bool:
        """Whether a usable AI provider was configured at startup."""
        return self.provider is not None

    # -------- Public API -------------------------------------------------

    def chat(
        self,
        history: list[dict],
        system: str = SYSTEM_PROMPT_LEGAL_CHAT,
        *,
        max_tokens: int = CHAT_MAX_TOKENS,
        reasoning_effort: str | None = None,
        temperature: float = CHAT_TEMPERATURE,
    ) -> str:
        """history: [{role, content}] for prior turns + latest user message.
        `reasoning_effort` is passed to Groq's reasoning models only."""
        if not self.enabled:
            raise AIServiceUnavailable(
                message="The AI assistant is not configured.",
                hint="Set GROQ_API_KEY (recommended), OPENAI_API_KEY, or GEMINI_API_KEY in backend/.env.",
            )

        # Try the active provider first; if it rate-limits / fails, walk
        # down the fallback chain in priority order.
        order = ["groq", "openai", "gemini"]
        order.remove(self.provider)
        order.insert(0, self.provider)

        # Every model call carries the delimiter rule (app/ai/prompt_guard.py).
        system = prompt_guard.with_guard(system)

        last_err: AIServiceUnavailable | None = None
        for prov in order:
            if not self._has_provider(prov):
                continue
            try:
                if prov != self.provider:
                    logger.info(f"Falling back from {self.provider} to {prov}")
                return self._chat_with_provider(
                    prov, history, system, max_tokens, reasoning_effort, temperature,
                )
            except AIServiceUnavailable as e:
                last_err = e
                continue
        if last_err is not None:
            raise last_err
        raise AIServiceUnavailable(message="No AI provider available.")

    def _has_provider(self, name: str) -> bool:
        return {
            "groq": self._groq is not None,
            "openai": self._openai is not None,
            "gemini": self._gemini is not None,
        }.get(name, False)

    def rewrite_search_query(self, query: str, *, v2: bool = False) -> str:
        """Rewrite a user's question into a short search query before
        embedding, with two jobs in one pass:
          1. Compress long, multi-clause questions down to the core issue.
          2. Translate everyday/layperson phrasing into the actual legal
             terminology Pakistani statutes use — e.g. a husband
             "pronouncing divorce" is "talaq" (Muslim Family Laws
             Ordinance), not the generic English word "divorce", which
             instead pulls the embedding toward irrelevant statutes like
             the Divorce Act 1869 (a Christian-marriage civil-divorce law).

        This runs on every query, not just long ones — job 2 matters just
        as much for a short, clean sentence as for a long rambling one; a
        71-character question in plain English can still rank the right
        statute passage below an irrelevant title-word match.

        `v2` selects REWRITE_PROMPT_V2 at temperature 0 (see below).

        Never breaks retrieval: falls back to the original query untouched
        if no provider is configured or the call fails for any reason."""
        if not self.enabled:
            return query
        system, temperature = (
            (REWRITE_PROMPT_V2, REWRITE_TEMPERATURE_V2) if v2
            else (REWRITE_PROMPT_V1, CHAT_TEMPERATURE)
        )
        try:
            rewritten = self.chat(
                [{"role": "user", "content": prompt_guard.user_text(query)}], system=system,
                max_tokens=REWRITE_MAX_TOKENS, reasoning_effort=REWRITE_REASONING_EFFORT,
                temperature=temperature,
            ).strip()
            return prompt_guard.strip_markers(rewritten) or query
        except AIServiceUnavailable:
            return query

    def summarise(self, text: str, hint: str = "", *, focus_gaps: bool = False) -> str:
        """`focus_gaps` (kb-v2 C10, with REASONING_V2): section 5 asks for this
        document's own gaps, not a generic checklist."""
        if not self.enabled:
            raise AIServiceUnavailable(
                message="AI summarisation is not configured.",
                hint="Set OPENAI_API_KEY or GEMINI_API_KEY in backend/.env.",
            )
        prompt = (
            "Summarise the following Pakistani legal document. Output sections:\n"
            "1) Summary (4-6 sentences in plain language)\n"
            "2) Parties (named individuals/entities)\n"
            "3) Key dates (in document order)\n"
            "4) Key clauses / obligations\n"
            + ("5) Points to review: gaps in THIS document only (events with no date, amounts or dates that don't "
               "match, annexures referred to but not numbered or attached, blanks left to fill). No generic "
               "checklist; never say something is missing unless the document really doesn't contain it.\n\n"
               if focus_gaps else "5) Risk flags or missing standard clauses\n\n") +
            f"Document type hint: {hint}\n\n{prompt_guard.document(text[:SUMMARY_MAX_CHARS])}"
        )
        history = [{"role": "user", "content": prompt}]
        sys_msg = "You are a Pakistani legal analyst. Be precise and concise."
        return self.chat(history, system=sys_msg)

    def complete_json(self, prompt: str, system: str, *, max_tokens: int, temperature: float = 0.0,
                      reasoning_effort: str | None = "low") -> str:
        """One JSON-mode completion (kb-v2 C4, the Document Analysis reasoning
        layer). Unlike chat(), a 429 is raised as RateLimitedError (with the
        provider's retry-after) instead of falling back, so the caller can
        back off; other failures raise AIServiceUnavailable. If the provider
        refuses JSON mode (400), the call is repeated once without it."""
        if not self.enabled:
            raise AIServiceUnavailable(message="The AI assistant is not configured.")
        if self.provider not in ("groq", "openai"):
            return self.chat([{"role": "user", "content": prompt}], system=system, max_tokens=max_tokens,
                             temperature=temperature)
        client = self._groq if self.provider == "groq" else self._openai
        model = settings.GROQ_MODEL if self.provider == "groq" else settings.OPENAI_MODEL
        kwargs = {"model": model, "temperature": temperature, "max_tokens": max_tokens,
                  "messages": [{"role": "system", "content": prompt_guard.with_guard(system)},
                               {"role": "user", "content": prompt}]}
        if self.provider == "groq" and reasoning_effort:
            kwargs["extra_body"] = {"reasoning_effort": reasoning_effort}
        for json_mode in (True, False):
            try:
                resp = client.chat.completions.create(
                    **kwargs, **({"response_format": {"type": "json_object"}} if json_mode else {}))
                return _content(resp, max_tokens)
            except Exception as e:  # noqa: BLE001
                status = getattr(e, "status_code", None)
                if status == 429:
                    raise RateLimitedError(f"{self.provider}: rate limit reached", _retry_after(e)) from e
                if status == 400 and json_mode:
                    logger.warning(f"{self.provider} refused JSON mode ({e}); retrying without it")
                    continue
                logger.warning(f"{self.provider} JSON completion failed: {type(e).__name__}: {e}")
                raise AIServiceUnavailable(message="The AI service rejected this request.",
                                           hint=f"{self.provider}: {type(e).__name__}") from e
        raise AssertionError("unreachable")

    # -------- Provider implementations -----------------------------------

    def _chat_with_provider(
        self, provider: str, history: list[dict], system: str,
        max_tokens: int = CHAT_MAX_TOKENS, reasoning_effort: str | None = None,
        temperature: float = CHAT_TEMPERATURE,
    ) -> str:
        if provider == "groq":
            return self._chat_groq(history, system, max_tokens, reasoning_effort, temperature)
        if provider == "openai":
            return self._chat_openai(history, system, max_tokens, temperature)
        if provider == "gemini":
            return self._chat_gemini(history, system)
        raise AIServiceUnavailable(message=f"Unknown provider: {provider}")

    def _chat_groq(
        self, history: list[dict], system: str,
        max_tokens: int = CHAT_MAX_TOKENS, reasoning_effort: str | None = None,
        temperature: float = CHAT_TEMPERATURE,
    ) -> str:
        try:
            resp = self._groq.chat.completions.create(
                model=settings.GROQ_MODEL,
                messages=[{"role": "system", "content": system}, *history],
                temperature=temperature,
                max_tokens=max_tokens,
                # Not a named argument in openai 1.51; Groq reads it from the body.
                extra_body={"reasoning_effort": reasoning_effort} if reasoning_effort else None,
            )
            return _content(resp, max_tokens)
        except Exception as e:  # noqa: BLE001
            logger.warning(f"Groq chat failed: {type(e).__name__}: {e}")
            if getattr(e, "status_code", None) == 429:
                # Still raised as AIServiceUnavailable (chat() falls back across providers on any
                # error, unlike complete_json()) but the hint says "rate limited" plainly, so a
                # caller like the simulator can give the user a clear wait-and-retry message
                # instead of a generic one.
                raise AIServiceUnavailable(
                    message="The AI service rate-limited this request.",
                    hint=f"Groq: rate limited (retry after {_retry_after(e) or '?'}s). Trying fallback provider...",
                )
            raise AIServiceUnavailable(
                message="The AI service rejected this request.",
                hint=f"Groq: {type(e).__name__}. Trying fallback provider...",
            )

    def _chat_openai(
        self, history: list[dict], system: str, max_tokens: int = CHAT_MAX_TOKENS,
        temperature: float = CHAT_TEMPERATURE,
    ) -> str:
        try:
            resp = self._openai.chat.completions.create(
                model=settings.OPENAI_MODEL,
                messages=[{"role": "system", "content": system}, *history],
                temperature=temperature,
                max_tokens=max_tokens,
            )
            return _content(resp, max_tokens)
        except Exception as e:  # noqa: BLE001
            logger.warning(f"OpenAI chat failed: {type(e).__name__}: {e}")
            raise AIServiceUnavailable(
                message="The AI service rejected this request.",
                hint=f"OpenAI: {type(e).__name__}. Try again or check billing.",
            )

    def _chat_gemini(self, history: list[dict], system: str) -> str:
        try:
            # Gemini takes prior turns as start_chat history and the latest
            # turn as the send_message argument. System prompt prepended to
            # the latest message.
            gemini_history = [
                {
                    "role": "user" if h["role"] == "user" else "model",
                    "parts": [h["content"]],
                }
                for h in history[:-1]
            ]
            chat_session = self._gemini.start_chat(history=gemini_history)
            last_msg = history[-1]["content"]
            full_prompt = f"{system}\n\nUser Question: {last_msg}" if system else last_msg
            response = chat_session.send_message(full_prompt)
            return response.text
        except Exception as e:  # noqa: BLE001
            logger.warning(f"Gemini chat failed: {type(e).__name__}: {e}")
            raise AIServiceUnavailable(
                message="The AI service rejected this request.",
                hint=f"Gemini: {type(e).__name__}. Try again or check quota.",
            )


_singleton: AIClient | None = None


def get_ai_client() -> AIClient:
    """The process-wide AIClient, created on first call."""
    global _singleton
    if _singleton is None:
        _singleton = AIClient()
    return _singleton

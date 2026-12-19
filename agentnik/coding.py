"""Shared sanitization and validation for coding history."""
import re


MAX_CONTEXT_CHARS = 16_000_000


def valid_coding_context(context):
    return (isinstance(context, dict) and set(context) == {'task', 'answer'}
            and all(isinstance(v, str) and len(v) <= MAX_CONTEXT_CHARS for v in context.values()))


def context_text(value, limit=MAX_CONTEXT_CHARS):
    return re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]','',str(value))[:limit]


def plain(value):
    return context_text(value, 2048)


def coding_messages(context):
    return [{'role': 'user', 'text': context['task']},
            {'role': 'assistant', 'text': context['answer']}]

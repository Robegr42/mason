"""Shared rendering for local token accounting and inference."""


def render_chat(tokenizer, messages):
    rendered = tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
    if not isinstance(rendered, str) or any(
        item["role"] == "system" and item["content"] not in rendered for item in messages
    ):
        raise ValueError("La plantilla omitió o modificó el mensaje de sistema.")
    return rendered

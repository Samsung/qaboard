"""
The conversation, in two files:
- transcript.json, for QA-Board's transcript viewer, which aligns it with the reference run's, turn by turn: the messages
  with the tool calls and their results, the tools the model was given, the checks as scores, tokens and times
  (https://samsung.github.io/qaboard/docs/viewers#transcripts).
- transcript.txt, the same as text, to read in a terminal or to search (../story_checks.py). No times or token counts.
"""
import json


def prompt_text(prompt: dict) -> str:
    """The system prompt, with its example conversations: the model gets those as earlier turns (qa/agent.py)"""
    examples = ['\n'.join(['## Example', *(f"{m['role']}: {m['content']}" for m in example)]) for example in prompt['examples']]
    return '\n\n'.join([prompt['text'], *examples])


def document(name: str, events: list, checks: list, prompt: dict, tool_schemas: list, model: str) -> dict:
    """transcript.json: messages in OpenAI's shape, and around them the words of Inspect's samples"""
    messages = [{'role': 'system', 'content': prompt_text(prompt)}]
    model_calls = []   # what each turn cost, by the message's id
    error = None
    for e in events:
        if e['kind'] == 'operator':
            messages.append({'role': 'user', 'content': e['text']})
        elif e['kind'] == 'assistant':
            id_ = f"turn-{e['turn']}"
            message = {'role': 'assistant', 'id': id_, 'content': e.get('answer', '')}
            if e.get('thought'):
                message['reasoning'] = e['thought']
            if 'tool' in e:
                message['tool_calls'] = [{'id': f"call-{e['turn']}", 'type': 'function',
                                          'function': {'name': e['tool'], 'arguments': json.dumps(e['arguments'])}}]
            elif 'error' in e:
                message['content'] = e.get('raw', '')
            messages.append(message)
            model_calls.append({'event': 'model', 'output': {
                'choices': [{'message': {'id': id_}}], 'time': e['seconds'],
                'usage': {'input_tokens': e['tokens_in'], 'output_tokens': e['tokens_out']}}})
            if 'error' in e:   # the agent loop answers in the tool's place: qa/agent.py
                messages.append({'role': 'tool', 'content': '', 'error': e['error']})
        elif e['kind'] == 'tool':
            call = messages[-1]['tool_calls'][0]
            messages.append({'role': 'tool', 'tool_call_id': call['id'], 'name': e['tool'],
                             'content': '' if e.get('error') else json.dumps(e['result'], ensure_ascii=False),
                             **({'error': e['error']} if e.get('error') else {})})
        elif e['kind'] == 'stopped':
            error = e['text']
    turns = [e for e in events if e['kind'] == 'assistant']
    return {
        'id': name,
        'messages': messages,
        'tools': tool_schemas,
        # Inspect's values: C correct, I incorrect
        'scores': {c['check']: {'value': 'C' if c['passed'] else 'I', 'explanation': c['why']} for c in checks},
        'model_usage': {model: {'input_tokens': sum(t['tokens_in'] for t in turns), 'output_tokens': sum(t['tokens_out'] for t in turns)}},
        'total_time': sum(e['seconds'] for e in events if 'seconds' in e),
        'events': model_calls,
        **({'error': error} if error else {}),
    }


def args(arguments: dict) -> str:
    return ', '.join(f'{k}={json.dumps(v)}' for k, v in arguments.items())


def text(events: list) -> str:
    blocks = []
    for e in events:
        if e['kind'] == 'operator':
            blocks.append(f"[operator]\n{e['text']}")
        elif e['kind'] == 'assistant':
            lines = [f"[assistant, turn {e['turn']}]"]
            if e.get('thought'):
                lines.append(f"(thinking) {e['thought']}")
            if 'tool' in e:
                lines.append(f"-> {e['tool']}({args(e['arguments'])})")
            elif 'answer' in e:
                lines.append(e['answer'])
            else:
                lines.append(f"(error) {e.get('error')}: {e.get('raw', '')}")
            blocks.append('\n'.join(lines))
        elif e['kind'] == 'tool':
            body = f"error: {e['error']}" if e.get('error') else json.dumps(e['result'], ensure_ascii=False)
            blocks.append(f"[{e['tool']}]\n{body}")
        elif e['kind'] == 'stopped':
            blocks.append(f"[stopped]\n{e['text']}")
    return '\n\n'.join(blocks) + '\n'

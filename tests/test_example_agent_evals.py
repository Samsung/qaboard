"""examples/agent-evals: the conversation it saves for the transcript viewer, without a model"""
import importlib.util
import json
import unittest
from pathlib import Path

EXAMPLE = Path(__file__).resolve().parent.parent / 'examples' / 'agent-evals'


def load(name):
  spec = importlib.util.spec_from_file_location(f'agent_evals_{name}', EXAMPLE / 'qa' / f'{name}.py')
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  return module


class TestTranscript(unittest.TestCase):
  def document(self, events, checks=()):
    prompt = {'text': 'You are the assistant.', 'examples': [[{'role': 'user', 'content': 'Hi'}, {'role': 'assistant', 'content': 'Hello'}]]}
    return json.loads(json.dumps(load('transcript').document('lookup/one', events, list(checks), prompt, [{'name': 'get_status'}], 'small')))

  def turn(self, n, **more):
    return {'kind': 'assistant', 'turn': n, 'raw': '{}', 'tokens_in': 10, 'tokens_out': 2, 'seconds': 0.5, **more}

  def test_messages_scores_and_usage(self):
    doc = self.document([
      {'kind': 'operator', 'text': 'How is K3-001?'},
      self.turn(1, thought='Look it up', tool='get_status', arguments={'robot': 'K3-001'}),
      {'kind': 'tool', 'tool': 'get_status', 'result': {'status': 'idle'}, 'error': None, 'executed': True, 'seconds': 0.1},
      self.turn(2, answer='It is idle.'),
    ], [{'check': 'max_turns 3', 'passed': True, 'why': '2 turns'}, {'check': 'called', 'passed': False, 'why': 'no'}])
    self.assertEqual([m['role'] for m in doc['messages']], ['system', 'user', 'assistant', 'tool', 'assistant'])
    self.assertIn('## Example\nuser: Hi\nassistant: Hello', doc['messages'][0]['content'])
    call = doc['messages'][2]['tool_calls'][0]
    self.assertEqual(json.loads(call['function']['arguments']), {'robot': 'K3-001'})
    self.assertEqual(doc['messages'][3]['tool_call_id'], call['id'])
    self.assertEqual(doc['messages'][2]['reasoning'], 'Look it up')
    self.assertEqual(doc['scores'], {'max_turns 3': {'value': 'C', 'explanation': '2 turns'}, 'called': {'value': 'I', 'explanation': 'no'}})
    self.assertEqual(doc['model_usage'], {'small': {'input_tokens': 20, 'output_tokens': 4}})
    self.assertAlmostEqual(doc['total_time'], 1.1)

  def test_an_answer_that_cannot_be_read_and_a_conversation_that_stopped(self):
    doc = self.document([{'kind': 'operator', 'text': 'Hi'}, self.turn(1, error='not JSON', raw='{oops'), {'kind': 'stopped', 'text': 'max_turns'}])
    self.assertEqual(doc['messages'][2]['content'], '{oops')
    self.assertEqual(doc['messages'][3]['error'], 'not JSON')
    self.assertEqual(doc['error'], 'max_turns')

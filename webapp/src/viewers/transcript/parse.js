// Reads conversations with LLMs into one shape, whatever wrote them:
// - Inspect's eval logs as JSON (`inspect eval --log-format json`, `inspect log convert --to json`): the whole eval,
//   with its samples and epochs; or one sample (an EvalSample)
// - promptfoo's results as JSON (`promptfoo eval -o results.json`): each test, provider and prompt, with its repeats as
//   epochs. `qa upload` saves a run per test with its part of that file (qaboard/promptfoo.py)
// - {messages: [...]} or a list of messages, in Inspect's, OpenAI's (chat completions, responses) or Anthropic's
//   shape; as JSON, or JSON lines with a message or a conversation per line
// Our words are Inspect's (https://inspect.aisi.org.uk/): sample, epoch, messages, scores.
//
// parseTranscript(text) returns
//   { format, eval: {task, model, created, status, metrics: [{scorer, name, value}]} | null, samples: [sample] }
//   sample:  { key, id, epoch, input, target, messages, tools, scores, usage, time, error, metadata }
//   message: { role: system|user|assistant|tool, text, reasoning, attachments: [type], tool_calls: [{id, name, arguments}],
//              tool_call_id, name, error, model, usage: {input, output, total} | null, time: seconds | null }
//   tool:    { name, description, parameters }
//   score:   { name, value, passed: true|false|null, answer, explanation }
// and throws an Error that says why when the text isn't a conversation.

const is_object = x => x !== null && typeof x === 'object' && !Array.isArray(x);
const as_text = x => x === undefined || x === null ? '' : typeof x === 'string' ? x : JSON.stringify(x, null, 2);

// Tool calls' arguments: an object. OpenAI sends them as a JSON string.
function parse_arguments(args) {
  if (typeof args !== 'string') return args ?? {};
  try {
    const parsed = JSON.parse(args);
    return is_object(parsed) ? parsed : args;
  } catch {
    return args;
  }
}

function tool_error(error) {
  if (!error) return null;
  if (typeof error === 'string') return error;
  return [error.type, error.message].filter(Boolean).join(': ') || JSON.stringify(error);
}

// The parts of a message's content: text, reasoning, tool calls and results (Anthropic keeps them in the content),
// and the kinds of what we don't show (images, audio...)
function read_content(content) {
  const out = { text: [], reasoning: [], attachments: [], tool_calls: [], tool_results: [] };
  if (typeof content === 'string') {
    out.text.push(content);
    return out;
  }
  if (is_object(content)) content = [content];
  if (!Array.isArray(content)) return out;
  for (const part of content) {
    if (typeof part === 'string') out.text.push(part);
    else if (!is_object(part)) continue;
    else if (['text', 'input_text', 'output_text', 'refusal'].includes(part.type) || (part.type === undefined && typeof part.text === 'string'))
      out.text.push(part.text ?? part.refusal ?? '');
    else if (part.type === 'reasoning' || part.type === 'thinking' || part.type === 'redacted_thinking')
      out.reasoning.push(part.redacted || part.type === 'redacted_thinking' ? '(redacted)' : part.reasoning ?? part.thinking ?? part.summary ?? '');
    else if (part.type === 'tool_use' && part.name)
      out.tool_calls.push({ id: part.id, name: part.name, arguments: parse_arguments(part.input ?? part.arguments) });
    else if (part.type === 'tool_result')
      out.tool_results.push({ tool_call_id: part.tool_use_id, text: read_content(part.content).text.join('\n'), error: part.is_error ? 'error' : null });
    else out.attachments.push(part.type || 'data');
  }
  return out;
}

const ROLES = { system: 'system', developer: 'system', user: 'user', human: 'user', assistant: 'assistant', ai: 'assistant', model: 'assistant', tool: 'tool', function: 'tool' };

// One message as written, to one or more of ours (Anthropic's tool results are parts of a user message)
function read_message(raw) {
  if (!is_object(raw)) return [];
  // OpenAI's responses API: items that aren't messages
  if (raw.type === 'function_call')
    return [message('assistant', { tool_calls: [{ id: raw.call_id ?? raw.id, name: raw.name, arguments: parse_arguments(raw.arguments) }] })];
  if (raw.type === 'function_call_output')
    return [message('tool', { text: as_text(raw.output), tool_call_id: raw.call_id })];
  if (raw.type === 'reasoning' && !raw.role)
    return [message('assistant', { reasoning: read_content(raw.summary ?? raw.content).text.join('\n') })];

  const role = ROLES[String(raw.role ?? '').toLowerCase()];
  if (!role) return [];
  const content = read_content(raw.content);
  const tool_calls = [
    ...content.tool_calls,
    ...(Array.isArray(raw.tool_calls) ? raw.tool_calls : []).filter(is_object).map(call => {
      // Inspect: {function: "name", arguments: {}}; OpenAI: {function: {name, arguments: "{}"}}
      const fn = is_object(call.function) ? call.function : { name: call.function ?? call.name, arguments: call.arguments };
      return { id: call.id, name: String(fn.name ?? '?'), arguments: parse_arguments(fn.arguments), ...(call.parse_error ? { error: call.parse_error } : {}) };
    }),
  ];
  const reasoning = [...content.reasoning, ...(typeof raw.reasoning_content === 'string' ? [raw.reasoning_content] : []), ...(typeof raw.reasoning === 'string' ? [raw.reasoning] : [])];
  const messages = [];
  // tool results first: they answer the previous message's calls
  for (const result of content.tool_results) messages.push(message('tool', result));
  const has_own = content.text.some(Boolean) || reasoning.length || tool_calls.length || content.attachments.length;
  if (has_own || !content.tool_results.length)
    messages.push(message(role, {
      id: raw.id,
      text: content.text.join('\n'),
      reasoning: reasoning.filter(Boolean).join('\n\n'),
      attachments: content.attachments,
      tool_calls,
      tool_call_id: raw.tool_call_id,
      name: role === 'tool' ? (typeof raw.function === 'string' ? raw.function : raw.name) : undefined,
      error: role === 'tool' ? tool_error(raw.error) : null,
      model: raw.model,
    }));
  return messages;
}

const message = (role, fields) => ({
  role, id: undefined, text: '', reasoning: '', attachments: [], tool_calls: [], tool_call_id: undefined, name: undefined, error: null,
  model: undefined, usage: null, time: null, ...fields,
});

// Tool results name their tool when the message doesn't: from the call they answer
function name_tool_results(messages) {
  const names = new Map();
  for (const m of messages) {
    for (const call of m.tool_calls) if (call.id) names.set(call.id, call.name);
    if (m.role === 'tool' && !m.name && names.has(m.tool_call_id)) m.name = names.get(m.tool_call_id);
  }
  return messages;
}

const read_messages = raw => name_tool_results((Array.isArray(raw) ? raw : []).flatMap(read_message));

// Tool definitions: Inspect's {name, description, parameters}, OpenAI's {type: function, function: {...}},
// Anthropic's {name, description, input_schema}
function read_tools(raw) {
  if (!Array.isArray(raw)) return [];
  return raw.filter(is_object).map(t => {
    const fn = is_object(t.function) ? t.function : t;
    return { name: String(fn.name ?? '?'), description: fn.description ?? '', parameters: fn.parameters ?? fn.input_schema ?? null };
  }).filter(t => t.name !== '?');
}

// Inspect's scores: "C" correct, "I" incorrect, "P" partial, "N" no answer; or numbers, booleans, objects
function passed(value) {
  if (value === 'C' || value === true || value === 1) return true;
  if (value === 'I' || value === 'N' || value === false || value === 0) return false;
  return null;
}
function read_scores(raw) {
  if (!is_object(raw)) return [];
  return Object.entries(raw).map(([name, score]) => {
    const s = is_object(score) && 'value' in score ? score : { value: score };
    return { name, value: s.value, passed: passed(s.value), answer: s.answer ?? null, explanation: s.explanation ?? null };
  });
}

const TOKENS = { input: 'input_tokens', output: 'output_tokens', total: 'total_tokens', reasoning: 'reasoning_tokens', cache_read: 'input_tokens_cache_read' };
function read_usage(raw) {
  if (!is_object(raw)) return null;
  const usage = {};
  for (const [key, field] of Object.entries(TOKENS)) {
    const value = raw[field] ?? (key === 'input' ? raw.prompt_tokens : key === 'output' ? raw.completion_tokens : undefined);
    if (Number.isFinite(value)) usage[key] = value;
  }
  if (usage.total === undefined && (usage.input !== undefined || usage.output !== undefined)) usage.total = (usage.input ?? 0) + (usage.output ?? 0);
  return Object.keys(usage).length ? usage : null;
}
// model_usage: {"<model>": usage}, summed
function sum_usage(by_model) {
  if (!is_object(by_model)) return null;
  const total = {};
  for (const raw of Object.values(by_model)) {
    const usage = read_usage(raw);
    for (const [k, v] of Object.entries(usage ?? {})) total[k] = (total[k] ?? 0) + v;
  }
  return Object.keys(total).length ? total : null;
}

// Inspect's events say what each model call cost and how long each tool took, and which tools the model was given
function read_events(events, messages) {
  const by_id = new Map(messages.filter(m => m.id).map(m => [m.id, m]));
  let tools = [];
  for (const event of Array.isArray(events) ? events : []) {
    if (!is_object(event)) continue;
    if (event.event === 'model') {
      if (Array.isArray(event.tools) && event.tools.length) tools = read_tools(event.tools);
      const output = event.output;
      const m = by_id.get(output?.choices?.[0]?.message?.id);
      if (m) {
        m.usage = read_usage(output.usage);
        m.time = Number.isFinite(output.time) ? output.time : Number.isFinite(event.working_time) ? event.working_time : null;
      }
    } else if (event.event === 'tool') {
      const m = by_id.get(event.message_id);
      if (m && Number.isFinite(event.working_time)) m.time = event.working_time;
    }
  }
  return tools;
}

function read_sample(raw, index) {
  const messages = read_messages(raw.messages);
  const event_tools = read_events(raw.events, messages);
  const input = Array.isArray(raw.input) ? read_messages(raw.input).filter(m => m.role === 'user').map(m => m.text).join('\n') : as_text(raw.input);
  const id = raw.id ?? index + 1;
  const epoch = Number.isFinite(raw.epoch) ? raw.epoch : 1;
  return {
    key: `${id}#${epoch}`,
    id, epoch, input,
    target: Array.isArray(raw.target) ? raw.target.join(', ') : as_text(raw.target),
    messages,
    tools: event_tools.length ? event_tools : read_tools(raw.tools),
    scores: read_scores(raw.scores),
    usage: sum_usage(raw.model_usage) ?? read_usage(raw.usage),
    time: Number.isFinite(raw.total_time) ? raw.total_time : Number.isFinite(raw.time) ? raw.time : null,
    error: tool_error(raw.error),
    metadata: is_object(raw.metadata) ? raw.metadata : {},
  };
}

// A conversation written as {messages} (or Anthropic's request {system, messages}): one sample
function read_conversation(raw, index = 0) {
  const system = raw.system !== undefined && !(Array.isArray(raw.messages) && raw.messages.some(m => m?.role === 'system'))
    ? [{ role: 'system', content: raw.system }] : [];
  return read_sample({ ...raw, messages: [...system, ...raw.messages] }, index);
}

function read_inspect_log(raw) {
  const metrics = [];
  for (const score of raw.results?.scores ?? [])
    for (const [name, metric] of Object.entries(score?.metrics ?? {}))
      if (Number.isFinite(metric?.value)) metrics.push({ scorer: score.name ?? score.scorer, name: metric.name ?? name, value: metric.value });
  return {
    format: 'inspect-log',
    eval: {
      task: raw.eval.task_display_name ?? raw.eval.task ?? null,
      model: raw.eval.model ?? null,
      created: raw.eval.created ?? null,
      status: raw.status ?? null,
      error: tool_error(raw.error),
      metrics,
    },
    samples: (raw.samples ?? []).filter(is_object).map(read_sample),
  };
}

// promptfoo names the prompts by their text when they have no label: those are "prompt 1"... or their file's name, like
// qaboard/promptfoo.py names them
function promptfoo_prompt_names(rows) {
  const names = new Map();
  for (const row of [...rows].sort((a, b) => (a.promptIdx ?? 0) - (b.promptIdx ?? 0))) {
    const label = promptfoo_label(row);
    if (names.has(label)) continue;
    const file = /^([^\s:]+\.\w+): /.exec(label);
    const is_text = label.length > 40 || label.includes('\n') || label.includes('{{');
    names.set(label, file ? file[1] : is_text ? `prompt ${names.size + 1}` : label);
  }
  return names;
}
const promptfoo_label = row => String(is_object(row.prompt) ? row.prompt.label ?? row.prompt.raw ?? '' : row.prompt ?? '');
const promptfoo_provider = row => String(is_object(row.provider) ? row.provider.label || row.provider.id : row.provider ?? '');

// What was sent: messages as JSON, else a text for the user
function read_prompt(raw) {
  if (typeof raw === 'string' && /^\s*[[{]/.test(raw)) {
    try {
      const parsed = JSON.parse(raw);
      const messages = read_messages(Array.isArray(parsed) ? parsed : parsed.messages);
      if (messages.length) return messages;
    } catch { /* a text that starts like JSON */ }
  }
  return raw ? [message('user', { text: as_text(raw) })] : [];
}

// The answer: a text, tool calls in OpenAI's shape, a message, or any JSON
function read_output(output) {
  if (output === undefined || output === null) return [];
  const calls = Array.isArray(output) ? output : output.tool_calls;
  if (Array.isArray(calls) && calls.length && calls.every(call => is_object(call?.function) || call?.type === 'tool_use'))
    return Array.isArray(output) && output[0].type === 'tool_use'
      ? read_message({ role: 'assistant', content: output })
      : read_message({ role: 'assistant', content: output.content, tool_calls: calls });
  return [message('assistant', { text: as_text(output) })];
}

function read_promptfoo_scores(results) {
  const seen = new Map();
  return (Array.isArray(results) ? results : []).filter(is_object).map(result => {
    const { type, metric, value } = is_object(result.assertion) ? result.assertion : {};
    const name = String(metric ?? type ?? 'assertion');
    seen.set(name, (seen.get(name) ?? 0) + 1);
    // what it checked: promptfoo's reason says it only when it fails
    const checked = [type, as_text(value)].filter(Boolean).join(' ');
    return {
      name: seen.get(name) > 1 ? `${name} #${seen.get(name)}` : name, value: result.score ?? result.pass, passed: Boolean(result.pass), answer: null,
      explanation: result.pass && result.reason === 'Assertion passed' ? checked || null : result.reason ?? null,
    };
  });
}

const is_promptfoo = x => is_object(x) && Array.isArray(x.results?.results) && x.results.results.some(row => is_object(row?.testCase));

function read_promptfoo(raw) {
  const rows = raw.results.results.filter(row => is_object(row?.testCase));
  const prompts = promptfoo_prompt_names(rows);
  const providers = new Set(rows.map(promptfoo_provider));
  const samples = rows.map(row => {
    const variables = is_object(row.vars) ? row.vars : row.testCase.vars ?? {};
    const values = Object.values(variables).map(as_text);
    // multi-turn providers give the whole conversation
    const conversation = read_messages(row.response?.metadata?.messages ?? row.metadata?.messages);
    const answer = read_output(row.response?.output);
    const messages = conversation.some(m => m.role === 'assistant') ? conversation : [...read_prompt(row.prompt?.raw), ...answer];
    const last = messages.findLast(m => m.role === 'assistant');
    const usage = is_object(row.tokenUsage) ? read_usage({ prompt_tokens: row.tokenUsage.prompt, completion_tokens: row.tokenUsage.completion, total_tokens: row.tokenUsage.total }) : null;
    if (last) last.model ??= promptfoo_provider(row);
    const id = [
      row.testCase.description || values.join(', ').replace(/\s+/g, ' ').slice(0, 80) || `test ${(row.testIdx ?? 0) + 1}`,
      providers.size > 1 ? promptfoo_provider(row) : null,
      prompts.size > 1 ? prompts.get(promptfoo_label(row)) : null,
    ].filter(Boolean).join(' · ');
    const epoch = (row.repeatIndex ?? 0) + 1;
    return {
      key: `${id}#${epoch}`, id, epoch, target: '', messages, tools: [],
      input: values.length === 1 ? values[0] : Object.entries(variables).map(([k, v]) => `${k}: ${as_text(v)}`).join('\n'),
      scores: read_promptfoo_scores(row.gradingResult?.componentResults), usage,
      time: Number.isFinite(row.latencyMs) ? row.latencyMs / 1000 : null,
      // 2: it couldn't run. When an assertion fails, `error` repeats its reason
      error: row.failureReason === 2 ? as_text(row.error) || 'error' : null,
      metadata: { ...row.testCase.metadata, ...(Number.isFinite(row.cost) ? { cost: row.cost } : {}) },
    };
  });
  return {
    format: 'promptfoo',
    eval: {
      task: raw.config?.description ?? null,
      model: providers.size === 1 ? [...providers][0] : null,
      created: raw.results.timestamp ?? null, status: null, error: null,
      metrics: rows.length > 1 ? [{ scorer: 'promptfoo', name: 'pass rate', value: rows.filter(row => row.success).length / rows.length }] : [],
    },
    samples,
  };
}

const is_message = x => is_object(x) && (x.role !== undefined || ['function_call', 'function_call_output'].includes(x.type));
const is_conversation = x => is_object(x) && Array.isArray(x.messages);

function read_json(data) {
  if (is_object(data) && is_object(data.eval) && (Array.isArray(data.samples) || data.results || data.status)) {
    const log = read_inspect_log(data);
    if (!log.samples.length) throw new Error("this Inspect log has no samples: it was written with log_samples off, or it is only the header");
    return log;
  }
  if (is_promptfoo(data)) return read_promptfoo(data);
  if (is_conversation(data))
    return { format: data.epoch !== undefined || data.scores !== undefined ? 'inspect-sample' : 'messages', eval: null, samples: [read_conversation(data)] };
  if (Array.isArray(data) && data.length && data.every(is_conversation))
    return { format: 'messages', eval: null, samples: data.map(read_conversation) };
  if (Array.isArray(data) && data.some(is_message))
    return { format: 'messages', eval: null, samples: [read_sample({ messages: data }, 0)] };
  throw new Error("no messages: expected an Inspect log, promptfoo's results, {\"messages\": [...]} or a list of messages");
}

export function parseTranscript(text) {
  if (typeof text !== 'string') text = text === undefined || text === null ? '' : JSON.stringify(text);
  const trimmed = text.trim();
  if (!trimmed) throw new Error('the file is empty');
  let data;
  try {
    data = JSON.parse(trimmed);
  } catch (error) {
    // JSON lines: a message or a conversation per line
    const lines = trimmed.split('\n').map(l => l.trim()).filter(Boolean);
    try {
      data = lines.map(l => JSON.parse(l));
    } catch {
      throw new Error(`not JSON (${error.message})`);
    }
  }
  const transcript = read_json(data);
  const has_messages = transcript.samples.some(s => s.messages.length);
  if (!has_messages && transcript.format !== 'promptfoo') throw new Error('no messages with a role we know (system, user, assistant, tool)');
  // the same id and epoch twice: keep them apart
  const seen = new Map();
  for (const sample of transcript.samples) {
    const n = seen.get(sample.key) ?? 0;
    seen.set(sample.key, n + 1);
    if (n) sample.key = `${sample.key}#${n + 1}`;
  }
  return transcript;
}

// What a sample is in numbers, for its summary
export function sampleStats(sample) {
  const calls = sample.messages.flatMap(m => m.tool_calls);
  return {
    messages: sample.messages.length,
    turns: sample.messages.filter(m => m.role === 'assistant').length,
    tool_calls: calls.length,
    tool_errors: sample.messages.filter(m => m.role === 'tool' && m.error).length + calls.filter(c => c.error).length,
    tokens: sample.usage?.total ?? null,
    time: sample.time,
  };
}

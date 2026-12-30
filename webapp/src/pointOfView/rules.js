// What a reviewer who knows the usual traps would say of the facts (facts.js), in this order: tests that are gone, what got worse
// (where, and whether the summary hides it) and what it bought, else what got better, else that nothing notable changed.
// It describes and doesn't judge: no advice on what deserves people's time, no verdict on shipping. And it's short.
//
// Like qaboard/point_of_view/rules.py, that `qa gate` uses, tested on the same cases (__tests__/parity.test.js): change one, change
// the other. Design: docs/design/point-of-view.md
import { plural } from "../utils/plural";

const max_details = 4;
// A run that gets this much worse is worth a sentence, even when most get better
const large_change = 0.25;

// "3 of 10 runs". A metric that only some runs have says so: "both runs" of 10 would read as all of them
const runs_of = (facts, m, count) => {
  const some = m.compared < facts.runs - facts.failed - facts.added - facts.not_compared ? ' that measure it' : '';
  if (count !== m.compared) return `${count} of ${plural(m.compared, 'run')}${some}`;
  return count === 1 ? `the only run${some && ' that measures it'}` : count === 2 ? `both runs${some}` : `all ${count} runs${some}`;
};

const slice_of = (facts, m) => facts.slices.find(s => s.metric === m.label);
const metric_of = (facts, key) => facts.metrics.find(m => m.key === key);

// counters beside what matters (a metric that isn't a main one) are for the details
const regressions = facts => {
  const worse = facts.metrics.filter(m => m.worse_runs > 0).sort((a, b) => b.severity - a.severity);
  const has_main = worse.some(m => m.main);
  return worse.filter(m => m.main || !has_main);
};

const improvements = facts => {
  // 4 better and 3 worse of 200 runs isn't an improvement, whatever the average says
  const better = facts.metrics.filter(m => m.better_runs > 0 && m.better_runs >= 2 * m.worse_runs && m.summary !== 'worse').sort((a, b) => b.gain - a.gain);
  const main = better.filter(m => m.main);
  // beside the main metrics, only what is large: a benchmark that takes half the time
  return main.length > 0 ? main : better.filter(m => m.gain >= 0.1 && m.better_runs >= 0.75 * m.compared);
};

// About as many runs get worse as better, and about as much: coin tosses split like this. Not when runs miss their target since,
// or when those that get worse have something in common. And when the summary or most of those runs get worse, only if no run
// gets much worse: one that explodes isn't a coin toss.
const is_both_ways = (facts, m) => {
  if (m.newly_missed > 0 || m.severity > 1.5 * m.gain || slice_of(facts, m)) return false;
  if (m.summary !== 'worse' && m.better_runs >= m.worse_runs) return true;
  return m.worse_runs < 2 * m.better_runs && m.worst_size < large_change;
};

// Times that move both ways, on a few runs, or beside what the project watches: nothing says it's the change
const is_only_noise = (facts, m) => m.time && m.newly_missed === 0
  && (!m.main || (m.worse_runs * 3 <= m.compared && !slice_of(facts, m)) || (m.better_runs * 2 >= m.worse_runs && m.severity < 0.35));

const quoted = name => {
  const text = name.trim().replace(/\s+/g, ' ');
  return `"${text.length <= 60 ? text : `${text.slice(0, 59)}…`}"`;
};

const regression_text = (facts, m) => {
  const slice = slice_of(facts, m);
  const how = `${m.worse_runs > 1 ? 'up to ' : ''}${m.worst_change}${m.newly_missed > 0 && m.key !== 'failed' ? `, past its target ${m.target}` : ''}`;
  // QA-Board's own name for the failed tests of a test report (qaboard/junit.py)
  const what = m.key === 'failed' && m.better === 'lower' && m.newly_missed > 0 ? 'Tests now fail' : `${m.name} got worse`;
  // the most precise: where it's much worse than on the others
  if (m.mostly) return `${what} on ${runs_of(facts, m, m.worse_runs)}, mostly ${quoted(m.mostly)} (${how})`;
  if (slice && !(slice.runs === m.worse_runs && m.worse_runs === m.compared))
    return `${what} ${slice.elsewhere_worse > 0 ? 'mostly' : 'only'} on ${quoted(slice.name)} runs (${slice.worse_runs} of ${slice.runs}, ${how})`;
  return `${what} on ${runs_of(facts, m, m.worse_runs)} (${how})${m.better_runs >= m.worse_runs && !m.time ? `, better on ${m.better_runs}` : ''}`;
};

// Fewer tests than in the reference: a suite goes green too when its failing tests are deleted
const tests_text = facts => {
  const tests = metric_of(facts, 'tests'), failed = metric_of(facts, 'failed');
  if (!tests || tests.worse_runs === 0 || tests.better !== 'higher') return null;
  const slice = slice_of(facts, tests);
  return `${failed && parseFloat(failed.new) === 0 ? 'No test fails, but fewer tests ran' : 'Fewer tests ran'}: ${tests.ref} → ${tests.new}${slice && slice.elsewhere_worse === 0 ? `, all on ${quoted(slice.name)}` : ''}`;
};

// Not where as many runs get better: we say so, and the average is right
const is_hidden = m => m.summary !== 'worse' && m.compared > 2 && m.better_runs < m.worse_runs;

const names = (metrics, most = 2) => {
  const shown = metrics.slice(0, most).map(m => m.label);
  return metrics.length > most ? `${shown.join(', ')} and ${metrics.length - most} more` : shown.join(' and ');
};

// PSNR (+3.6 dB) and Noise (-33%) improved
// ..."PSNR (+3.6 dB), Noise (-33%) and 1 more improved": the others are in the details
const max_gains = 2;
const gains_text = gains => {
  const shown = gains.slice(0, max_gains).map(m => `${m.label} (${m.summary === 'better' ? m.change : `up to ${m.best_change}`})`);
  const more = gains.length - shown.length;
  return `${more > 0 ? `${shown.join(', ')} and ${more} more` : shown.join(' and ')} improved`;
};

const has_capitals = text => /\p{Lu}/u.test(text);
// But not names like mAP or p99
const capitalized = sentence => /[\p{Lu}\d]/u.test(sentence.split(' ')[0].slice(1)) ? sentence : sentence[0].toUpperCase() + sentence.slice(1);
const after_but = sentence => has_capitals(sentence.split(' ')[0].slice(1)) ? sentence : sentence[0].toLowerCase() + sentence.slice(1);

const aggregation_name = m => ({ sum: 'total', mean: 'average', geomean: 'geometric mean' })[m.aggregation] ?? m.aggregation;
const not_compared_text = ({ not_compared, reference }) =>
  `${plural(not_compared, 'run')} ${not_compared === 1 ? "isn't" : "aren't"} compared with ${reference}: ${not_compared === 1 ? 'its' : 'their'} annotations are different.`;
const misses_text = facts => `${plural(facts.new_misses, 'run')} now ${facts.new_misses === 1 ? 'misses its' : 'miss their'} targets`;
// A time that noise could move that much: less than half as much again
const is_small_time = m => m.time && /^[+-]\d+%$/.test(m.worst_change ?? '') && Math.abs(parseInt(m.worst_change, 10)) < 50;

const details_of = facts => {
  const found = [];
  if (facts.removed > 0) found.push(`${plural(facts.removed, 'run')} of ${facts.reference} ${facts.removed === 1 ? 'has' : 'have'} no counterpart here: removed, or renamed`);
  const tests = tests_text(facts);
  if (tests) found.push(tests);
  const worse = regressions(facts);
  // those of a metric are said with it, below
  if (facts.new_misses > 0 && !worse.slice(0, 4).some(m => m.newly_missed >= facts.new_misses)) found.push(`${misses_text(facts)}: ${facts.new_miss_reasons.join('; ')}`);
  for (const m of worse.filter(m => m.key !== 'tests' || !tests).slice(0, 4))
    found.push([
      regression_text(facts, m),
      is_hidden(m) && `The ${aggregation_name(m)} doesn't show it: ${m.ref} → ${m.new}`,
      is_small_time(m) && 'Measured times vary from run to run',
    ].filter(Boolean).join('. '));
  for (const m of improvements(facts).slice(0, 3)) {
    const met = m.newly_met > 0 ? `. ${plural(m.newly_met, 'run')} now ${m.newly_met === 1 ? 'meets' : 'meet'} its target ${m.target}` : '';
    found.push(`${m.name} improved on ${runs_of(facts, m, m.better_runs)}: ${m.summary === 'better' ? `${m.ref} → ${m.new} (${m.change})` : `up to ${m.best_change}`}${met}`);
  }
  if (facts.others_worse > 0) found.push(`${plural(facts.others_worse, 'other metric')} got worse on some runs, none of the project's main ones`);
  if (facts.added > 0) found.push(`${plural(facts.added, 'run')} ${facts.added === 1 ? 'has' : 'have'} nothing to compare with in ${facts.reference}`);
  if (facts.passed_after_retry > 0) found.push(`${plural(facts.passed_after_retry, 'run')} only passed after another attempt`);
  return found;
};

// Of the runs that crashed, which are new: the page has it next to how many failed
const failures_text = facts => {
  if (facts.failed === 0) return '';
  const they = facts.failed === 1 ? 'It' : 'They';
  if (facts.new_failures === facts.failed) return `${they} worked in ${facts.reference}.`;
  if (facts.new_failures > 0) return `${facts.new_failures} of them worked in ${facts.reference}.`;
  return facts.known_failures === facts.failed ? `${they} failed in ${facts.reference} too.` : '';
};

const both_ways_text = (facts, m) =>
  `${m.name} moved both ways: worse on ${runs_of(facts, m, m.worse_runs)}, better on ${m.better_runs} (${m.summary === 'same' ? `the ${aggregation_name(m)} is about the same` : `${m.change} for the ${aggregation_name(m)}`}).`;

const nothing_notable = (facts, noisy, balanced) => {
  // the page shows these numbers in red
  const slower = noisy.filter(m => m.main && m.summary === 'worse').slice(0, 2);
  if (slower.length > 0) return `No notable change besides ${slower.map(m => `${m.label} (${m.change})`).join(' and ')}: times vary from run to run.`;
  const moved = balanced.find(m => m.main && !m.time);
  return moved ? both_ways_text(facts, moved) : 'No notable change in the metrics.';
};

/**
 * { tone, text, failures, start, details }
 * - tone: 'look' (something got worse), 'mixed' (worse and better), 'fine' (better, or nothing notable), 'wait' (not finished), 'unknown' (nothing to compare)
 * - failures: of the runs that failed, which are new
 * - start: of facts.first, the run to open first, or null
 * - details: what the text doesn't say already
 */
export const view_of = facts => {
  const nothing = { tone: 'unknown', text: '', failures: '', start: null, details: [] };
  const failures = failures_text(facts);
  const crashed = facts.first.find(r => r.crashed) ?? null;
  if (!facts.metrics.some(m => m.main)) {
    // nothing else is
    if (facts.not_compared > 0 && facts.status === 'complete') return { ...nothing, text: not_compared_text(facts), failures, start: crashed };
    // without the project's key metrics, we don't know what matters
    return nothing;
  }
  // the page says that runs aren't finished
  if (facts.status === 'running') return { ...nothing, tone: 'wait', failures, start: crashed };
  if (facts.status === 'missing') return { ...nothing, failures, start: crashed };
  // e.g. a tuning: each run is compared with the reference's only run of its input. Tuning analysis compares them
  if (facts.unlike * 2 >= facts.runs) return nothing;

  const moved = regressions(facts);
  const noisy = moved.filter(m => is_only_noise(facts, m));
  const balanced = moved.filter(m => !noisy.includes(m) && is_both_ways(facts, m));
  const worse = moved.filter(m => !noisy.includes(m) && !balanced.includes(m));
  const tests = tests_text(facts);
  // deleting the tests that fail isn't an improvement
  const gains = improvements(facts).filter(m => !worse.includes(m) && !(tests && m.key === 'failed'));
  const newly_missing = () => facts.first.find(r => r.is_new && r !== crashed) ?? null;
  let bad = [], start = null, both_ways = false;
  if (tests) {
    bad.push(`${tests}.`);
    start = metric_of(facts, 'tests').worst_run;
  }
  if (facts.removed > 0) bad.push(`${plural(facts.removed, 'run')} of ${facts.reference} ${facts.removed === 1 ? 'is' : 'are'} gone.`);
  if (worse.length > 0 && !tests) {
    const [first, ...rest] = worse;
    if (facts.new_misses > 0 && first.newly_missed === 0) {
      bad.push(`${misses_text(facts)}.`);
      start = newly_missing();
    }
    const others = rest.filter(m => m.severity >= 0.25 * first.severity);
    bad.push(`${[regression_text(facts, first), others.length > 0 && `So did ${names(others)}`, is_hidden(first) && `The ${aggregation_name(first)} hides it`].filter(Boolean).join('. ')}.`);
    start ??= first.worst_run ?? facts.first.find(r => r.what.includes(`${first.label} `)) ?? null;
    both_ways = first.better_runs >= first.worse_runs && !first.time;
  } else if (facts.new_misses > 0 && !tests) {
    bad.push(`${misses_text(facts)}.`);
    start = newly_missing();
  }

  let sentences = bad.slice(0, 2);
  if (gains.length > 0 && bad.length < 2) {
    const text = gains_text(gains);
    const exception = balanced.find(m => m.main && m.worst_size >= large_change && gains.slice(0, max_gains).includes(m));
    if (bad.length === 0) {
      const nothing_worse = facts.failed === 0 && facts.not_compared === 0 && facts.others_worse === 0 && !facts.metrics.some(m => m.worse_runs > 0);
      sentences = [`${text}${nothing_worse ? ', and nothing got worse' : ''}.`];
      if (exception) {
        // most of its runs get better: that's first
        bad = [`Not on every run: ${exception.label} got worse on ${runs_of(facts, exception, exception.worse_runs)} (${exception.worse_runs > 1 ? 'up to ' : ''}${exception.worst_change}).`];
        sentences.push(...bad);
        start = exception.worst_run ?? facts.first.find(r => r.what.includes(`${exception.label} `)) ?? null;
      }
    // runs that are gone didn't buy it
    } else if (worse.length === 0) sentences.push(`${text}.`);
    // what the change is about comes first
    else if (gains[0].gain > 2 * worse[0].severity) sentences = [`${text}.`, ...bad.map(b => `But ${after_but(b)}`)];
    else sentences.push(`In exchange, ${text}.`);
  }
  const lower = balanced.find(m => m.main && !m.time && m.summary === 'worse');
  // the page shows its average in red
  if (lower && sentences.length === 1) sentences.push(both_ways_text(facts, lower));
  if (sentences.length === 0) sentences = [nothing_notable(facts, noisy, balanced)];
  if (facts.settings_change && (facts.other_settings - facts.unlike) * 2 >= facts.runs) sentences.push(`The settings changed too: ${facts.settings_change}.`);
  if (facts.not_compared > 0) sentences.push(not_compared_text(facts));
  const text = sentences.map(capitalized).join(' ');
  return {
    tone: bad.length > 0 && (gains.length > 0 || both_ways) ? 'mixed' : bad.length > 0 || facts.new_failures > 0 ? 'look' : 'fine',
    text, failures, start: crashed ?? start, details: details_of(facts).filter(d => !text.includes(d)).slice(0, max_details),
  };
};

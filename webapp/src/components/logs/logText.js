// Logs as text to compare: what a terminal shows, without colors, and without the times that differ in every run.
import { stripAnsi, terminalLine } from './logLines'

export const plainLog = text => text.split('\n').map(line => stripAnsi(terminalLine(line))).join('\n')


// Dates with a time, and times of day with seconds: "2026-10-10T10:00:00.123Z", "Sat Oct 10 10:00:00 2026", "10:00:00,123".
// Not dates alone (inputs and versions are often named by date), nor durations ("12 ms"): their changes say something.
const CLOCK = String.raw`\d{1,2}:\d{2}:\d{2}(?:[.,]\d+)?`
const TIMESTAMP = new RegExp([
  String.raw`\b\d{4}[-/.]\d{2}[-/.]\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:[.,]\d+)?)?(?: ?Z\b| ?[+-]\d{2}:?\d{2}\b)?`,
  String.raw`\b(?:(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun),? )?(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) +\d{1,2},? ${CLOCK}(?: \d{4}\b)?`,
  String.raw`(?<![\d:.])${CLOCK}(?![\d:])`,
].join('|'), 'g')
export const hideTimestamps = text => text.replace(TIMESTAMP, '‹time›')

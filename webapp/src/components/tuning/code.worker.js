// Runs the code of the values to try away from the page: code_runner.js stops it when it takes too long.
import { run_code } from './code';

// what the code returns goes back as data: functions or cycles in it would not
const as_data = result => {
  if (result.error) return result;
  try {
    return { value: JSON.parse(JSON.stringify(result.value)) };
  } catch (error) {
    return { error: `The code returns something that isn't data: ${error.message}`, line: null };
  }
};

self.addEventListener('message', ({ data: { id, text } }) => {
  self.postMessage({ id, result: as_data(run_code(text)) });
});

// Downloads a file the server makes from a request, e.g. an export's zip (POST /api/v1/exports/zip): a form submitted
// into a hidden frame, so that the browser saves the answer itself, with its progress, and with the session's cookies,
// like the app's other POSTs (same origin). Nothing is kept on the server between requests: downloading again submits
// again. An error, which the server answers as JSON instead of the file, shows in the page that asked (`onError`)
// rather than replacing it. Browsers fire no `load` for what they download.
const FRAME_MS = 10 * 60 * 1000;

const error_of = frame => {
  let text;
  try {
    text = frame.contentDocument?.body?.textContent?.trim();
  } catch {
    // a page we can't read: not ours
    return null;
  }
  if (!text) return null;
  try {
    const data = JSON.parse(text);
    return typeof data?.error === 'string' ? data.error : 'The download failed. Try again.';
  } catch {
    return 'The download failed. Try again.';
  }
};

let downloads = 0;

// `url`: where to POST, `request`: what the server reads, as JSON, from the form's `request` field
export const download_in_frame = (url, request, onError) => {
  const name = `qaboard-download-${++downloads}`;
  const frame = document.createElement('iframe');
  frame.style.display = 'none';
  frame.title = 'Download';
  frame.name = name;
  frame.addEventListener('load', () => {
    const error = error_of(frame);
    if (error) onError?.(error);
  });
  document.body.appendChild(frame);
  const form = document.createElement('form');
  form.method = 'post';
  form.action = url;
  form.target = name;
  form.style.display = 'none';
  const field = document.createElement('input');
  field.type = 'hidden';
  field.name = 'request';
  field.value = JSON.stringify(request);
  form.appendChild(field);
  document.body.appendChild(form);
  form.submit();
  form.remove();
  // downloads go on without it; the request itself ends after a few minutes on the server
  setTimeout(() => frame.remove(), FRAME_MS);
  return frame;
};

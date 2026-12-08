// The sign-up form's captcha (auth.captcha, backend/sign_in/captcha.py): Cloudflare Turnstile, hCaptcha or reCAPTCHA v2.
// They share one API: the script defines window.turnstile / hcaptcha / grecaptcha, whose render(element, {sitekey,
// callback, expired-callback, error-callback}) shows the widget. Answers are good once: remount it (a new `key`) after
// the server checked one.
import { useEffect, useRef, useState } from "react";
import { Intent } from "@blueprintjs/core";
import { Callout } from "../components/headings";

const globals = { turnstile: 'turnstile', hcaptcha: 'hcaptcha', recaptcha: 'grecaptcha' };
const loading = {};

// One <script> per provider, loaded the first time a form needs it => the provider's API
export const loadCaptcha = ({ provider, script }) => {
  const name = globals[provider];
  if (!name) return Promise.reject(new Error(`Unknown captcha ${provider}`));
  if (window[name]?.render) return Promise.resolve(window[name]);
  if (!loading[provider]) loading[provider] = new Promise((resolve, reject) => {
    const callback = `qaboardCaptchaLoaded_${provider}`;
    window[callback] = () => resolve(window[name]);
    const element = document.createElement('script');
    element.src = `${script}${script.includes('?') ? '&' : '?'}render=explicit&onload=${callback}`;
    element.async = true;
    element.addEventListener('error', () => {
      delete loading[provider];
      reject(new Error("Could not load the captcha"));
    }, { once: true });
    document.head.appendChild(element);
  });
  return loading[provider];
};

// `captcha`: {provider, site_key, script}. Calls onAnswer with the answer, or null when it expires.
export const Captcha = ({ captcha, onAnswer }) => {
  const container = useRef(null);
  const [error, setError] = useState(null);
  const { provider, site_key, script } = captcha;
  useEffect(() => {
    let cancelled = false;
    const element = container.current;
    loadCaptcha({ provider, script })
      .then(api => {
        if (cancelled || !element) return;
        element.innerHTML = '';
        api.render(element, {
          sitekey: site_key,
          callback: answer => onAnswer(answer),
          'expired-callback': () => onAnswer(null),
          'error-callback': () => onAnswer(null),
        });
      })
      .catch(error => { if (!cancelled) setError(error.message); });
    return () => {
      cancelled = true;
      if (element) element.innerHTML = '';
    };
  }, [provider, site_key, script, onAnswer]);
  return <div style={{ marginBottom: 15 }}>
    <div ref={container} data-testid="captcha"/>
    {error && <Callout intent={Intent.WARNING} icon={null}>{error}: check that your browser can reach {new URL(script).hostname}, then reload the page.</Callout>}
  </div>;
};

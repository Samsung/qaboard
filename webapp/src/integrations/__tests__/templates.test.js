/**
 * Integrations' `${...}` templates (integrations/templates.js): what the docs promise works, and a qaboard.yaml can't run code as
 * whoever opens the page.
 * Run with: cd webapp && npm test -- templates
 */
import { fill_template, secrets_in, TemplateError } from '../templates';
import { make_eval_templates_recursively } from '../evalTemplates';

const page = {
  commit: { id: '0123456789abcdef', branch: 'feature/Fast ISP', message: 'Faster' },
  branch: 'feature/Fast ISP',
  git: { web_url: 'https://github.com/org/repo', default_branch: 'main' },
  project_parts: ['org', 'repo', 'isp'],
  user: { user_name: null, is_logged: false },
  batch: 'default',
  count: 3,
};
const fill = template => fill_template(template, page);

// what a qaboard.yaml could try: none is a global, a prototype, a constructor or a function of the page
const attacks = [
    "${constructor.constructor('window.__template_ran = true')()}",
    "${commit.constructor.constructor('window.__template_ran = true')()}",
    "${''.constructor.constructor('window.__template_ran = true')()}",
    "${commit.id.constructor('x')}",
    "${commit.__proto__}",
    "${commit['__proto__']['constructor']}",
    "${commit.toString()}",
    "${commit.hasOwnProperty('id')}",
    "${fetch('/api/v1/tokens', {method: 'POST'})}",
    "${window.location}",
    "${globalThis}",
    "${document.cookie}",
    "${this}",
    "${eval('1')}",
    "${Function('window.__template_ran = true')()}",
    "${(() => 1)()}",
    "${`nested`}",
    "${branch = 'x'}",
    "${commit.id.replace('0', fetch)}",
    "${'x'.repeat(1e9)}",
    "${commit.id.padStart(1e9)}",
    "${[1].map(String)}",
    "${import('x')}",
    "${new Date()}",
];

describe('templates', () => {
  it("fills what the docs show", () => {
    expect(fill('${git.web_url}/commit/${commit.id}/checks')).toBe('https://github.com/org/repo/commit/0123456789abcdef/checks');
    expect(fill('${encodeURIComponent(branch)}')).toBe('feature%2FFast%20ISP');
    expect(fill('${commit.id.slice(0, 8)}')).toBe('01234567');
    expect(fill('${project_parts[1]}/${project_parts.length}')).toBe('repo/3');
    expect(fill("${branch.toLowerCase().replaceAll(' ', '-')}")).toBe('feature/fast-isp');
    expect(fill('${branch.split("/")[0]}')).toBe('feature');
    expect(fill('${project_parts.join("-")}')).toBe('org-repo-isp');
  });

  it("fills expressions people may have written", () => {
    expect(fill("${user.user_name || 'anonymous'}")).toBe('anonymous');
    expect(fill("${user.user_name ?? 'nobody'}")).toBe('nobody');
    expect(fill("${batch === 'default' ? 'ci' : batch}")).toBe('ci');
    expect(fill('${count + 1}-${count === undefined}')).toBe('4-false');
    expect(fill('${commit?.id?.slice(0, 2)}')).toBe('01');
    expect(fill('${(count > 2) && "many"}')).toBe('many');
    expect(fill('${!user.is_logged}')).toBe('true');
    expect(fill('${user.user_name}')).toBe('null');
    expect(fill('${project_parts}')).toBe('org,repo,isp');
  });

  it("keeps text without templates as it is, and reads escapes like template literals did", () => {
    expect(fill('https://docs.example.com/a?b=c#d')).toBe('https://docs.example.com/a?b=c#d');
    expect(fill_template(3, page)).toBe(3);
    expect(fill_template(null, page)).toBe(null);
    expect(fill('cost: \\${commit.id}')).toBe('cost: ${commit.id}');
    expect(fill('\\\\\\\\server\\\\share')).toBe('\\\\server\\share');
    expect(fill("${'a}b'}")).toBe('a}b');
  });

  it("hides what it can't fill", () => {
    expect(() => fill('${ref_commit.id}')).toThrow(TemplateError);
    expect(() => fill('${commit.missing}')).toThrow(TemplateError);
    expect(() => fill('${commit.id')).toThrow(TemplateError);
    expect(() => fill('a`b')).toThrow(TemplateError);
  });

  // every one fails like a missing value: the integration is hidden, nothing ran
  it.each(attacks)("runs no code: %s", attack => {
    window.__template_ran = false;
    expect(() => fill(attack)).toThrow(TemplateError);
    expect(window.__template_ran).toBe(false);
  });

  it("fills integrations recursively, hidden when a value is missing", () => {
    const evaluate = make_eval_templates_recursively({
      project: 'org/repo/isp', project_data: { data: { git: { path_with_namespace: 'org/repo', web_url: 'https://github.com/org/repo' } } },
      commit: { id: 'abc', branch: 'main' },
    });
    expect(evaluate({ text: 'Checks', href: '${git.web_url}/commit/${commit.id}', webhook: { json: { n: 1, sub: '${subproject}' } } }))
      .toEqual({ text: 'Checks', href: 'https://github.com/org/repo/commit/abc', webhook: { json: { n: 1, sub: 'isp' } } });
    expect(() => evaluate({ href: '${branch}' })).toThrow(TemplateError);
  });
});

describe('secrets', () => {
  it("leaves ${secrets.NAME} for the server, which knows their values", () => {
    expect(fill('Bearer ${secrets.BENCH_TOKEN}')).toBe('Bearer ${secrets.BENCH_TOKEN}');
    expect(fill('${ secrets.BENCH_TOKEN }/${commit.id.slice(0, 3)}')).toBe('${secrets.BENCH_TOKEN}/012');
    expect(secrets_in('${secrets.A}-${commit.id}-${secrets.B_2}')).toEqual(['A', 'B_2']);
    expect(secrets_in('no secrets')).toEqual([]);
  });

  it("can't do anything else with them: the page doesn't know them", () => {
    for (const template of ['${secrets.token}', '${secrets.A.slice(1)}', '${encodeURIComponent(secrets.A)}', '${secrets?.A}', '${secrets}'])
      expect(() => fill(template)).toThrow(TemplateError);
  });
});

// Renders the difference of what two viewers display, on the GPU.
//
// With a mask of where the images' own values differ (from the app: serverLayers.jsx), what the displayed colors show
// as identical, or as too small to color, but differs, shows as the faintest difference: red in "Any change", the
// colormap's first color in the others. Never more than a larger difference: the colors keep their order.
//
// All the viewers of the page share one WebGL context: browsers keep only ~16 per page. We draw there, and copy the
// result to each viewer's canvas. Without WebGL (or with images too large for the GPU) we compute it on the CPU,
// with the same functions as the values under the pointer (metrics.js).

import { colormap } from './colormaps';
import { CONTEXT_BELOW, FAINTEST, LOG_STEEPNESS, normalizeDiff, renderDiff as renderDiffOnCpu } from './metrics';

const METHODS = { absolute: 0, signed: 1, perceptual: 2, deltaE: 3, exact: 4 };

const VERTEX = `
attribute vec2 position;
varying vec2 uv;
void main() {
  uv = vec2(position.x + 1.0, 1.0 - position.y) / 2.0;
  gl_Position = vec4(position, 0.0, 1.0);
}`;

// Keep in sync with metrics.js
const FRAGMENT = `
precision highp float;
uniform sampler2D a;
uniform sampler2D b;
uniform sampler2D luts;
uniform sampler2D mask;
uniform sampler2D target;
uniform bool masked;
uniform bool versus;
uniform bool logarithmic;
uniform int method;
uniform float gain;
uniform float maximum;
varying vec2 uv;

const float CONTEXT_BELOW = ${CONTEXT_BELOW.toFixed(4)};
const float FAINTEST = ${FAINTEST.toFixed(4)};
const float LOG_STEEPNESS = ${LOG_STEEPNESS.toFixed(1)};

// 0-255, transparent pixels over white
vec3 opaque(vec4 c) { return 255.0 + (c.rgb * 255.0 - 255.0) * c.a; }
float luma(vec3 c) { return dot(c, vec3(0.299, 0.587, 0.114)); }
vec3 context(vec3 c) { return vec3((255.0 + (luma(c) - 255.0) * 0.1) / 255.0); }
// row 0: inferno, reversed. row 1: diverging
// the colors start FAINTEST in the colormaps: their first ones look like the faded image
float position(float amount) { return FAINTEST + (1.0 - FAINTEST) * min(amount, 1.0); }
vec3 heat(float amount) {
  float i = floor(255.0 * (1.0 - position(amount)) + 0.5);
  return texture2D(luts, vec2((i + 0.5) / 256.0, 0.25)).rgb;
}
vec3 diverging(float amount) {
  float i = floor(255.0 * (0.5 + 0.5 * sign(amount) * position(abs(amount))) + 0.5);
  return texture2D(luts, vec2((i + 0.5) / 256.0, 0.75)).rgb;
}
// the share of the colors an amount (0 to 1) gets
float scaled(float amount) {
  amount = min(amount, 1.0);
  return logarithmic ? log(1.0 + LOG_STEEPNESS * amount) / log(1.0 + LOG_STEEPNESS) : amount;
}

float yiq(vec3 c1, vec3 c2) {
  vec3 d = c1 - c2;
  float y = dot(d, vec3(0.29889531, 0.58662247, 0.11448223));
  float i = dot(d, vec3(0.59597799, -0.27417610, -0.32180189));
  float q = dot(d, vec3(0.21147017, -0.52261711, 0.31114694));
  return 0.5053 * y * y + 0.299 * i * i + 0.1957 * q * q;
}

float linear(float c) {
  c /= 255.0;
  return c <= 0.04045 ? c / 12.92 : pow((c + 0.055) / 1.055, 2.4);
}
float lab_f(float t) { return t > 216.0 / 24389.0 ? pow(t, 1.0 / 3.0) : (24389.0 / 27.0 * t + 16.0) / 116.0; }
vec3 lab(vec3 c) {
  vec3 l = vec3(linear(c.r), linear(c.g), linear(c.b));
  float fx = lab_f(dot(l, vec3(0.4124564, 0.3575761, 0.1804375)) / 0.95047);
  float fy = lab_f(dot(l, vec3(0.2126729, 0.7151522, 0.0721750)));
  float fz = lab_f(dot(l, vec3(0.0193339, 0.1191920, 0.9503041)) / 1.08883);
  return vec3(116.0 * fy - 16.0, 500.0 * (fx - fy), 200.0 * (fy - fz));
}
float hue(float b, float ap) {
  if (b == 0.0 && ap == 0.0) return 0.0;
  float h = degrees(atan(b, ap));
  return h < 0.0 ? h + 360.0 : h;
}
float deltaE2000(vec3 l1, vec3 l2) {
  float C_mean = (length(l1.yz) + length(l2.yz)) / 2.0;
  float C7 = pow(C_mean, 7.0);
  float G = 0.5 * (1.0 - sqrt(C7 / (C7 + 6103515625.0)));
  float a1p = (1.0 + G) * l1.y;
  float a2p = (1.0 + G) * l2.y;
  float C1p = length(vec2(a1p, l1.z));
  float C2p = length(vec2(a2p, l2.z));
  float h1p = hue(l1.z, a1p);
  float h2p = hue(l2.z, a2p);
  float dLp = l2.x - l1.x;
  float dCp = C2p - C1p;
  float dhp = 0.0;
  if (C1p * C2p != 0.0) {
    dhp = h2p - h1p;
    if (dhp > 180.0) dhp -= 360.0;
    else if (dhp < -180.0) dhp += 360.0;
  }
  float dHp = 2.0 * sqrt(C1p * C2p) * sin(radians(dhp / 2.0));
  float Lp_mean = (l1.x + l2.x) / 2.0;
  float Cp_mean = (C1p + C2p) / 2.0;
  float hp_mean = h1p + h2p;
  if (C1p * C2p != 0.0) {
    if (abs(h1p - h2p) <= 180.0) hp_mean /= 2.0;
    else hp_mean = (h1p + h2p < 360.0) ? (h1p + h2p + 360.0) / 2.0 : (h1p + h2p - 360.0) / 2.0;
  }
  float T = 1.0 - 0.17 * cos(radians(hp_mean - 30.0)) + 0.24 * cos(radians(2.0 * hp_mean))
    + 0.32 * cos(radians(3.0 * hp_mean + 6.0)) - 0.20 * cos(radians(4.0 * hp_mean - 63.0));
  float k = (hp_mean - 275.0) / 25.0;
  float d_theta = 30.0 * exp(-k * k);
  float Cp7 = pow(Cp_mean, 7.0);
  float R_C = 2.0 * sqrt(Cp7 / (Cp7 + 6103515625.0));
  float L50 = (Lp_mean - 50.0) * (Lp_mean - 50.0);
  float S_L = 1.0 + 0.015 * L50 / sqrt(20.0 + L50);
  float S_C = 1.0 + 0.045 * Cp_mean;
  float S_H = 1.0 + 0.015 * Cp_mean * T;
  float R_T = -sin(radians(2.0 * d_theta)) * R_C;
  float tl = dLp / S_L;
  float tc = dCp / S_C;
  float th = dHp / S_H;
  return sqrt(max(0.0, tl * tl + tc * tc + th * th + R_T * tc * th));
}

// How far apart two pixels are, as a share of the method's setting (metrics.js errorAmount)
float error(vec3 c1, vec3 c2) {
  if (method == 0) { vec3 d = abs(c1 - c2); return max(d.r, max(d.g, d.b)) * gain / 255.0; }
  if (method == 1) return abs(luma(c1) - luma(c2)) * gain / 255.0;
  if (method == 2) return sqrt(yiq(c1, c2) / 35215.0) / maximum;
  if (method == 3) return deltaE2000(lab(c1), lab(c2)) / maximum;
  return any(greaterThan(abs(c1 - c2), vec3(0.5))) ? 1.0 : 0.0;
}

void main() {
  vec3 ca = opaque(texture2D(a, uv));
  vec3 cb = opaque(texture2D(b, uv));
  // the images' values differ here (any coverage: zoomed out, the mask is smoothed)
  bool differs = masked && texture2D(mask, uv).a > 0.0;
  vec3 color;
  if (versus) {
    // which image is further from the target
    vec3 ct = opaque(texture2D(target, uv));
    float further = min(error(ca, ct), 1.0) - min(error(cb, ct), 1.0);
    float amount = sign(further) * scaled(abs(further));
    color = abs(amount) >= CONTEXT_BELOW / 2.0 ? diverging(amount) : context(ct);
  } else if (method == 0) {
    vec3 d = abs(ca - cb) * gain / 255.0;
    color = vec3(scaled(d.r), scaled(d.g), scaled(d.b));
  } else if (method == 1) {
    float shown = (luma(ca) - luma(cb)) * gain / 255.0;
    float amount = sign(shown) * scaled(abs(shown));
    if (abs(amount) >= CONTEXT_BELOW / 2.0) color = diverging(amount);
    else if (!differs) color = context(ca);
    // the faintest color of its sign; neither when the displayed brightness is the same
    else if (shown == 0.0) color = (diverging(CONTEXT_BELOW / 2.0) + diverging(-CONTEXT_BELOW / 2.0)) / 2.0;
    else color = diverging(sign(shown) * CONTEXT_BELOW / 2.0);
  } else if (method == 2 || method == 3) {
    float amount = scaled(error(ca, cb));
    color = amount >= CONTEXT_BELOW ? heat(amount) : differs ? heat(CONTEXT_BELOW) : context(ca);
  } else {
    color = differs || any(greaterThan(abs(ca - cb), vec3(0.5))) ? vec3(230.0, 30.0, 30.0) / 255.0 : context(ca);
  }
  gl_FragColor = vec4(color, 1.0);
}`;

const compile = (gl, type, source) => {
  const shader = gl.createShader(type);
  gl.shaderSource(shader, source);
  gl.compileShader(shader);
  if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(shader) ?? 'shader error');
  return shader;
};

let shared = null;
let gpu_failed = false;

const setup = () => {
  const canvas = document.createElement('canvas');
  const gl = canvas.getContext('webgl', { antialias: false, premultipliedAlpha: false, preserveDrawingBuffer: false, depth: false });
  if (!gl) throw new Error('No WebGL');
  const program = gl.createProgram();
  [compile(gl, gl.VERTEX_SHADER, VERTEX), compile(gl, gl.FRAGMENT_SHADER, FRAGMENT)].forEach(shader => gl.attachShader(program, shader));
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(program) ?? 'link error');
  gl.useProgram(program);

  gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
  const position = gl.getAttribLocation(program, 'position');
  gl.enableVertexAttribArray(position);
  gl.vertexAttribPointer(position, 2, gl.FLOAT, false, 0, 0);

  const texture = unit => {
    const t = gl.createTexture();
    gl.activeTexture(gl.TEXTURE0 + unit);
    gl.bindTexture(gl.TEXTURE_2D, t);
    // any size, not only powers of 2, and the actual pixels
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
    return t;
  };
  const textures = [texture(0), texture(1)];
  const mask_texture = texture(3);
  const target_texture = texture(4);
  texture(2);
  const luts = new Uint8Array(256 * 2 * 4);
  [colormap('inferno'), colormap('diverging')].forEach((lut, row) => {
    for (let i = 0; i < 256; i++) {
      luts.set([lut[3 * i], lut[3 * i + 1], lut[3 * i + 2], 255], 4 * (256 * row + i));
    }
  });
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, 256, 2, 0, gl.RGBA, gl.UNSIGNED_BYTE, luts);

  const uniform = name => gl.getUniformLocation(program, name);
  gl.uniform1i(uniform('a'), 0);
  gl.uniform1i(uniform('b'), 1);
  gl.uniform1i(uniform('luts'), 2);
  gl.uniform1i(uniform('mask'), 3);
  gl.uniform1i(uniform('target'), 4);
  const state = {
    canvas,
    gl,
    textures,
    mask_texture,
    target_texture,
    masked: uniform('masked'),
    versus: uniform('versus'),
    logarithmic: uniform('logarithmic'),
    method: uniform('method'),
    gain: uniform('gain'),
    maximum: uniform('maximum'),
    max_size: gl.getParameter(gl.MAX_TEXTURE_SIZE),
    lost: false,
  };
  canvas.addEventListener('webglcontextlost', event => {
    event.preventDefault();
    state.lost = true;
    if (shared === state) shared = null;
  });
  return state;
};

const renderOnGpu = (target, a, b, diff, width, height, mask, versus) => {
  if (gpu_failed) return false;
  if (!shared) {
    try {
      shared = setup();
    } catch (error) {
      console.warn(`The image viewer computes the difference on the CPU: ${error.message}`);
      gpu_failed = true;
      return false;
    }
  }
  const { canvas, gl, textures, max_size } = shared;
  if (width > max_size || height > max_size) return false;
  if (canvas.width !== width || canvas.height !== height) {
    canvas.width = width;
    canvas.height = height;
  }
  gl.viewport(0, 0, width, height);
  [a, b].forEach((source, unit) => {
    gl.activeTexture(gl.TEXTURE0 + unit);
    gl.bindTexture(gl.TEXTURE_2D, textures[unit]);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, source);
  });
  if (mask) {
    gl.activeTexture(gl.TEXTURE3);
    gl.bindTexture(gl.TEXTURE_2D, shared.mask_texture);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, mask);
  }
  if (versus) {
    gl.activeTexture(gl.TEXTURE4);
    gl.bindTexture(gl.TEXTURE_2D, shared.target_texture);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, versus);
  }
  gl.uniform1i(shared.masked, mask ? 1 : 0);
  gl.uniform1i(shared.versus, versus ? 1 : 0);
  const { method, gain = 1, max = 1, scale } = normalizeDiff(diff);
  gl.uniform1i(shared.logarithmic, scale === 'log' ? 1 : 0);
  gl.uniform1i(shared.method, METHODS[method]);
  gl.uniform1f(shared.gain, gain);
  gl.uniform1f(shared.maximum, max);
  gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
  // the drawing buffer is still there until we return to the event loop
  const context = target.getContext('2d');
  context.clearRect(0, 0, width, height);
  context.drawImage(canvas, 0, 0);
  return true;
};

const cors_message = "Can't compute the difference: the server doesn't allow reading the pixels (CORS headers).";

// The size of what a source shows: a canvas, or a <video> (its frame)
const sizeOf = source => typeof HTMLVideoElement !== 'undefined' && source instanceof HTMLVideoElement
  ? { width: source.videoWidth, height: source.videoHeight }
  : { width: source.width, height: source.height };

// The pixels of a source, at width x height: a canvas' are read as they are, others (videos) are drawn at that size
const pixelsOf = (source, width, height) => {
  if (typeof source.getContext === 'function') return source.getContext('2d').getImageData(0, 0, width, height).data;
  const canvas = document.createElement('canvas');
  canvas.width = width;
  canvas.height = height;
  const context = canvas.getContext('2d');
  context.drawImage(source, 0, 0, width, height);
  return context.getImageData(0, 0, width, height).data;
};

// Draws the difference of two canvases of the same size (what two viewers display) into `target`, resized to them.
// They can be <video> elements too: their current frames, compared at the same relative positions when their sizes differ.
// mask: a canvas of their size, opaque where the images' own values differ, or null (see the top of this file).
// versus: a canvas of their size, what both are compared with (e.g. their input): the difference of their errors
// against it shows instead, red where `a` is further from it than `b`, blue where it is closer (metrics.js).
// Throws an Error users can read, e.g. when the image server doesn't send CORS headers.
export const renderDiff = (target, a, b, diff, mask = null, versus = null) => {
  const size_a = sizeOf(a);
  const size_b = sizeOf(b);
  const size_versus = versus ? sizeOf(versus) : size_a;
  const width = Math.min(size_a.width, size_b.width, size_versus.width);
  const height = Math.min(size_a.height, size_b.height, size_versus.height);
  if (!width || !height) return;
  if (target.width !== width || target.height !== height) {
    target.width = width;
    target.height = height;
  }
  try {
    const usable_mask = mask && mask.width === width && mask.height === height ? mask : null;
    if (renderOnGpu(target, a, b, diff, width, height, usable_mask, versus)) return;
    const context = target.getContext('2d');
    const out = context.createImageData(width, height);
    renderDiffOnCpu(pixelsOf(a, width, height), pixelsOf(b, width, height), out.data, diff, usable_mask ? pixelsOf(usable_mask, width, height) : null, versus ? pixelsOf(versus, width, height) : null);
    context.putImageData(out, 0, 0);
  } catch (error) {
    if (error?.name === 'SecurityError') throw new Error(cors_message, { cause: error });
    throw error;
  }
};

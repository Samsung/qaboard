// The World Coordinate System of FITS images: where a pixel is on the sky, or along any linear axis.
// https://fits.gsfc.nasa.gov/fits_wcs.html
//
// Linear axes, and the most common projection of the sky, TAN (gnomonic). For the others (SIN, ZEA, with SIP
// distortions...) we give no coordinates rather than wrong ones: the readout has the pixels.

const RADIANS = Math.PI / 180;

// The cards that say where the pixels are, from a header ({ KEY: value }). null when there are none.
const CARDS = ['CTYPE1', 'CTYPE2', 'CRPIX1', 'CRPIX2', 'CRVAL1', 'CRVAL2', 'CUNIT1', 'CUNIT2', 'CDELT1', 'CDELT2', 'CROTA2', 'CD1_1', 'CD1_2', 'CD2_1', 'CD2_2', 'PC1_1', 'PC1_2', 'PC2_1', 'PC2_2', 'LONPOLE', 'LATPOLE', 'RADESYS', 'EQUINOX'];
export const wcs_of = header => {
  const wcs = Object.fromEntries(CARDS.filter(card => header[card] !== undefined && header[card] !== '').map(card => [card, header[card]]));
  return wcs.CRVAL1 !== undefined || wcs.CDELT1 !== undefined || wcs.CD1_1 !== undefined ? wcs : null;
};

// Pixels (from 0, at their centers) => the plane of the projection, in the units of the axes
const intermediate = (wcs, column, row) => {
  const u = column + 1 - (wcs.CRPIX1 ?? 0);
  const v = row + 1 - (wcs.CRPIX2 ?? 0);
  if (['CD1_1', 'CD1_2', 'CD2_1', 'CD2_2'].some(card => wcs[card] !== undefined))
    return [(wcs.CD1_1 ?? 0) * u + (wcs.CD1_2 ?? 0) * v, (wcs.CD2_1 ?? 0) * u + (wcs.CD2_2 ?? 0) * v];
  const [sx, sy] = [wcs.CDELT1 ?? 1, wcs.CDELT2 ?? 1];
  if (['PC1_1', 'PC1_2', 'PC2_1', 'PC2_2'].some(card => wcs[card] !== undefined))
    return [sx * ((wcs.PC1_1 ?? 1) * u + (wcs.PC1_2 ?? 0) * v), sy * ((wcs.PC2_1 ?? 0) * u + (wcs.PC2_2 ?? 1) * v)];
  const angle = (wcs.CROTA2 ?? 0) * RADIANS;
  return [sx * u * Math.cos(angle) - sy * v * Math.sin(angle), sx * u * Math.sin(angle) + sy * v * Math.cos(angle)];
};

const NAMES = { RA: 'RA', DEC: 'Dec', GLON: 'l', GLAT: 'b', ELON: 'λ', ELAT: 'β' };

// The coordinates of the pixel at (column, row), from 0, the first row being the file's: [{ name, value, unit }], or [] when
// we can't tell
export const sky_position = (wcs, column, row) => {
  const [x, y] = intermediate(wcs, column, row);
  const types = [wcs.CTYPE1 ?? '', wcs.CTYPE2 ?? ''].map(type => String(type).trim());
  const projections = types.map(type => /^([A-Z]+)-+([A-Z]{3})(-SIP)?$/.exec(type));
  if (!projections[0] && !projections[1])
    return [x, y].map((offset, i) => ({ name: types[i] || 'xy'[i], value: offset + (wcs[`CRVAL${i + 1}`] ?? 0), unit: wcs[`CUNIT${i + 1}`] }));
  const [first, second] = projections;
  if (!first || !second || first[2] !== 'TAN' || second[2] !== 'TAN' || first[3] || second[3]) return [];
  // a native pole that isn't where TAN's is by default: rare
  if (![undefined, 180].includes(wcs.LONPOLE)) return [];
  if ([wcs.CUNIT1, wcs.CUNIT2].some(unit => unit !== undefined && !/^deg/i.test(unit))) return [];
  const swapped = /^(DEC|GLAT|ELAT)$/.test(first[1]);
  const [xi, eta] = (swapped ? [y, x] : [x, y]).map(v => v * RADIANS);
  const [lon0, lat0] = (swapped ? [wcs.CRVAL2, wcs.CRVAL1] : [wcs.CRVAL1, wcs.CRVAL2]).map(v => (v ?? 0) * RADIANS);
  const down = Math.cos(lat0) - eta * Math.sin(lat0);
  const lon = lon0 + Math.atan2(xi, down);
  const lat = Math.atan2(Math.sin(lat0) + eta * Math.cos(lat0), Math.hypot(xi, down));
  const sky = [((lon / RADIANS) % 360 + 360) % 360, lat / RADIANS];
  return (swapped ? [1, 0] : [0, 1]).map((which, i) => ({ name: NAMES[[first, second][i][1]] ?? [first, second][i][1], value: sky[which], unit: '°' }));
};

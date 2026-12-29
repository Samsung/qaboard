/** How projects number the frames of their videos. Run with: cd webapp && npm test -- numbering */
import { FROM_ZERO, frameIndex, frameNumber, frameRange, numberingOf } from '../numbering';

describe('numberingOf', () => {
  it('counts from 0 when nobody says otherwise, or says something else than numbers', () => {
    expect(numberingOf('a.mp4', [undefined, {}])).toBe(FROM_ZERO);
    expect(numberingOf('a.mp4', [{ first_frame: 'start', frame_step: 0 }, { first_frame: null, frame_step: -2 }])).toBe(FROM_ZERO);
    expect(numberingOf('a.mp4', [{ first_frame: true }])).toBe(FROM_ZERO);
  });

  it('takes the first source that says each', () => {
    expect(numberingOf('a.mp4', [{ first_frame: 1200 }, { first_frame: 1, frame_step: 2 }])).toEqual({ first: 1200, step: 2 });
    // from a spreadsheet
    expect(numberingOf('a.mp4', [{ first_frame: '1200' }])).toEqual({ first: 1200, step: 1 });
    // 0 is an answer
    expect(numberingOf('a.mp4', [{ first_frame: 0 }, { first_frame: 1 }])).toBe(FROM_ZERO);
  });

  it('finds the file, by its path then its name, when a run has several videos', () => {
    const sources = [{ first_frame: { 'front.mp4': 1200, 'crops/front.mp4': 1250 } }, { first_frame: 1 }];
    expect(numberingOf('front.mp4', sources).first).toBe(1200);
    expect(numberingOf('crops/front.mp4', sources).first).toBe(1250);
    expect(numberingOf('other/front.mp4', sources).first).toBe(1200);
    expect(numberingOf('rear.mp4', sources).first).toBe(1);
    expect(numberingOf('toString', sources).first).toBe(1);
  });
});

describe('numbers and indices', () => {
  const every_other = { first: 1200, step: 2 };
  it('go both ways', () => {
    expect(frameNumber(21, every_other)).toBe(1242);
    expect(frameIndex(1242, every_other)).toBe(21);
    for (let i = 0; i < 100; i++) expect(frameIndex(frameNumber(i, { first: 3, step: 0.1 }), { first: 3, step: 0.1 })).toBe(i);
  });
  it('a frame that was skipped shows the one before it', () => {
    expect(frameIndex(1243, every_other)).toBe(21);
    expect(frameIndex(1199, every_other)).toBe(-1);
  });
  it('says the range', () => expect(frameRange(100, every_other)).toBe('1200–1398'));
});

import assert from 'node:assert/strict';
import { loadPublicSchedule, parsePublicSchedule, scheduleDays, showDate, showOnDate, showTime } from '../src/lib/public-schedule.js';

const now = Date.parse('2026-11-15T07:10:00+07:00');
const feed = {
  rcat_public_schedule: {
    schema: 1, timezone: 'Asia/Bangkok',
    generated_at: Math.floor(now / 1000) - 20,
    expires_at: Math.floor(now / 1000) + 3540
  },
  shows: [{
    title: 'เพลงเกษตรไทย',
    starts_at: '2026-11-15T08:00:00+07:00',
    ends_at: '2026-11-15T09:00:00+07:00'
  }]
};

assert.equal(parsePublicSchedule(feed, now)?.shows[0].title, 'เพลงเกษตรไทย');
assert.equal(parsePublicSchedule({ ...feed, shows: [] }, now)?.shows.length, 0);
assert.equal(parsePublicSchedule({ ...feed, rcat_public_schedule: { ...feed.rcat_public_schedule, expires_at: now / 1000 - 1 } }, now), null);
assert.equal(parsePublicSchedule({ ...feed, rcat_public_schedule: { ...feed.rcat_public_schedule, timezone: 'UTC' } }, now), null);
assert.equal(parsePublicSchedule({ ...feed, shows: [{ ...feed.shows[0], starts_at: '2026-11-15 08:00:00' }] }, now), null);
assert.equal(parsePublicSchedule({ ...feed, shows: [{ ...feed.shows[0], ends_at: '2026-11-15T07:00:00+07:00' }] }, now), null);
assert.equal(parsePublicSchedule({ ...feed, shows: [{ ...feed.shows[0], title: null }] }, now), null);
assert.equal(scheduleDays(now)[0].date, '2026-11-15');
assert.equal(scheduleDays(now)[6].date, '2026-11-21');
assert.equal(showDate(feed.shows[0]), '2026-11-15');
assert.equal(showTime(feed.shows[0].starts_at), '08:00');

const overnight = {
  title: 'After midnight',
  starts_at: '2026-11-15T23:30:00+07:00',
  ends_at: '2026-11-16T01:00:00+07:00',
};
assert.equal(showOnDate(overnight, '2026-11-14'), false);
assert.equal(showOnDate(overnight, '2026-11-15'), true);
assert.equal(showOnDate(overnight, '2026-11-16'), true);
assert.equal(showOnDate(overnight, '2026-11-17'), false);
assert.equal(showOnDate({ ...overnight, ends_at: '2026-11-16T00:00:00+07:00' }, '2026-11-16'), false);
assert.equal(showOnDate(feed.shows[0], '2026-11-15'), true);

// A fetch that never resolves must still settle the visible loading state.
let signal;
let late;
const results = [];
await new Promise(resolve => {
  loadPublicSchedule(result => { results.push(result); resolve(); }, (_url, options) => {
    signal = options.signal;
    return new Promise(done => { late = done; });
  }, 10);
});
assert.deepEqual(results, [null]);
assert.equal(signal.aborted, true);
late(new Response(JSON.stringify(feed), {headers: {'content-type': 'application/json'}}));
await new Promise(resolve => setTimeout(resolve, 20));
assert.deepEqual(results, [null], 'late response must not change timeout state');

let cancelledSignal;
let cancelledResponse;
const cancelled = [];
const dispose = loadPublicSchedule(result => cancelled.push(result), (_url, options) => {
  cancelledSignal = options.signal;
  return new Promise(resolve => { cancelledResponse = resolve; });
}, 20);
dispose();
assert.equal(cancelledSignal.aborted, true);
cancelledResponse(new Response('{}', {headers: {'content-type': 'application/json'}}));
await new Promise(resolve => setTimeout(resolve, 40));
assert.deepEqual(cancelled, [], 'closed dialog must never receive results');

const current = Math.floor(Date.now()/1000);
const fresh = {...feed, rcat_public_schedule: {...feed.rcat_public_schedule,
  generated_at: current, expires_at: current + 60}};
const success = await new Promise(resolve => loadPublicSchedule(resolve,
  async () => new Response(JSON.stringify(fresh), {headers: {'content-type': 'application/json'}})));
assert.equal(success?.shows[0].title, feed.shows[0].title);
const failed = await new Promise(resolve => loadPublicSchedule(resolve, async () => { throw new Error('offline'); }));
assert.equal(failed, null);
console.log('RRN28_SCHEDULE_FRONTEND_TESTS=PASS');

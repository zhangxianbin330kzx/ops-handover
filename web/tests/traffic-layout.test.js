import {test} from 'node:test';
import assert from 'node:assert/strict';
import {compareTrafficFlows, isThreeRoomActive, threeRoomColors, trafficRoomColor, trafficRoomLabels, trafficCardSpans} from '../src/domain/traffic-layout.js';

test('three active rooms with positive traffic switch to three distinct colors automatically', () => {
  const threeActive = [{room:'机房A',percent:50},{room:'机房B',percent:30},{room:'机房C',percent:20}];
  assert.equal(isThreeRoomActive(threeActive), true);
  assert.deepEqual(threeActive.map((_,i) => trafficRoomColor(i, threeActive)), threeRoomColors);
  const twoActive = [{room:'机房A',percent:60},{room:'机房B',percent:40},{room:'机房C',percent:0}];
  assert.equal(isThreeRoomActive(twoActive), false);
});

test('secondary rooms stay to the right of other rooms and colliding display names remain distinct', () => {
  const flows = ['BJ-MP','SH-DB','BJ-DB','EU-OTHER'].map(room => ({room}));
  flows.sort(compareTrafficFlows);
  assert.deepEqual(trafficRoomLabels(flows), ['BJ-DB','SH-DB','OTHER','MP']);
});

test('wide traffic layouts balance counts and fill each row without spare card slots', () => {
  const layouts = new Map([
    [0,[]], [1,[1]], [2,[2]], [3,[3]], [4,[4]], [5,[3,2]], [6,[3,3]],
    [7,[4,3]], [8,[4,4]], [9,[3,3,3]], [10,[4,3,3]], [11,[4,4,3]], [12,[4,4,4]],
  ]);
  for (const [count, rows] of layouts) {
    const spans = trafficCardSpans(count,4);
    assert.equal(spans.length,count);
    let offset = 0;
    for (const size of rows) {
      assert.deepEqual(spans.slice(offset,offset+size),Array(size).fill(12/size));
      offset += size;
    }
  }
});

test('seven systems keep two columns on medium screens and a full-width final card', () => {
  assert.deepEqual(trafficCardSpans(7,2),[6,6,6,6,6,6,12]);
  assert.deepEqual(trafficCardSpans(7,1),[12,12,12,12,12,12,12]);
});

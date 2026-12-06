import test from 'node:test';
import assert from 'node:assert/strict';
import { getDueCards } from './srs.js';

test('SRS includes new and due cards but excludes future cards', () => {
  const cards = [0, 1, 2].map(card_index => ({ card_index }));
  const progress = { 1: { next_review_date: '2026-01-01T00:00:00Z' }, 2: { next_review_date: '2099-01-01T00:00:00Z' } };
  assert.deepEqual(getDueCards(cards, progress, Date.parse('2026-12-01')).map(card => card.card_index), [0, 1]);
});

test('reviewed single-card deck is complete until the next due date', () => {
  const cards = [{ card_index: 0 }];
  const progress = { 0: { next_review_date: '2026-12-04T00:00:00Z' } };
  assert.equal(getDueCards(cards, progress, Date.parse('2026-12-03')).length, 0);
  assert.equal(getDueCards(cards, progress, Date.parse('2026-12-04')).length, 1);
});

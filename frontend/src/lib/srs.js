export function getDueCards(cards, progress, now = Date.now()) {
  return cards.filter(card => {
    const due = progress[card.card_index]?.next_review_date;
    return !due || !Number.isFinite(Date.parse(due)) || Date.parse(due) <= now;
  }).sort((a, b) => {
    const first = progress[a.card_index]?.next_review_date;
    const second = progress[b.card_index]?.next_review_date;
    return (first ? Date.parse(first) || 0 : 0) - (second ? Date.parse(second) || 0 : 0);
  });
}

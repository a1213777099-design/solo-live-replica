(() => {
  if (window.__soloCloneCollector) return;

  const ROW_SELECTORS = [
    '[data-e2e="live-chat-message"]',
    '[data-e2e*="chat-message"]',
    '[class*="webcast-chatroom___item"]',
    '[class*="chatroom___item"]',
    '[class*="ChatMessage"]',
    '[class*="chat-message"]',
  ];
  const NAME_SELECTORS = [
    '[data-e2e*="nickname"]',
    '[class*="nickname"]',
    '[class*="user-name"]',
    '[class*="userName"]',
  ];
  const CONTENT_SELECTORS = [
    '[data-e2e*="comment-content"]',
    '[data-e2e*="chat-content"]',
    '[class*="webcast-chatroom___content-with-emoji-text"]',
    '[class*="content-with-emoji-text"]',
    '[class*="comment-content"]',
    '[class*="commentContent"]',
    '[class*="message-content"]',
  ];
  const DEDUPE_WINDOW = 90000;
  const MAX_BATCH = 40;
  const MAX_PENDING = 400;

  const fingerprints = new WeakMap();
  const recent = new Map();
  const pending = [];
  let observer = null;
  let firstPass = true;
  let stopped = false;

  const textOf = (node) => (node ? (node.textContent || '').replace(/\s+/g, ' ').trim() : '');

  function firstText(root, selectors) {
    for (const selector of selectors) {
      const value = textOf(root.querySelector(selector));
      if (value) return value;
    }
    return '';
  }

  function classify(row, content) {
    // The anchor's own messages carry a badge; they are not viewer danmaku.
    if (row.querySelector('img[src*="webcast_anchor_badge"]')) return null;
    if (/送出/.test(content)) return 'gift';
    if (/关注/.test(content)) return 'follow';
    if (/点赞|赞了/.test(content)) return 'like';
    if (/进入|来了/.test(content)) return 'enter';
    return 'comment';
  }

  function giftName(content) {
    const match = content.match(/送出(?:了)?\s*([^，。！？!?,]{1,20})/);
    return match ? match[1].trim() : '';
  }

  function collect() {
    if (stopped || !document.body) return;
    const now = Date.now();
    const rows = document.querySelectorAll(ROW_SELECTORS.join(','));
    rows.forEach((row) => {
      const viewer = firstText(row, NAME_SELECTORS);
      const content = firstText(row, CONTENT_SELECTORS);
      if (!content) return;
      const fingerprint = `${viewer}|${content}`;
      if (fingerprints.get(row) === fingerprint) return;
      fingerprints.set(row, fingerprint);

      const eventType = classify(row, content);
      if (!eventType) return;

      // Rows already on screen when the collector starts are history, not
      // new danmaku: remember them without emitting.
      if (firstPass) return;

      const lastSeen = recent.get(fingerprint);
      if (lastSeen && now - lastSeen < DEDUPE_WINDOW) return;
      recent.set(fingerprint, now);
      pending.push({
        viewer,
        message: content,
        event_type: eventType,
        gift_name: eventType === 'gift' ? giftName(content) : '',
      });
      if (pending.length > MAX_PENDING) pending.splice(0, pending.length - MAX_PENDING);
    });
    firstPass = false;

    if (recent.size > 600) {
      for (const [key, seen] of recent) {
        if (now - seen > DEDUPE_WINDOW) recent.delete(key);
      }
    }
  }

  function start() {
    collect();
    observer = new MutationObserver(() => collect());
    observer.observe(document.body, { childList: true, subtree: true, characterData: true });
    // Virtualised lists occasionally mutate outside the observed subtree.
    setInterval(collect, 1500);
  }

  window.__soloCloneCollector = {
    ready: true,
    drain(limit) {
      collect();
      return pending.splice(0, Math.min(limit || MAX_BATCH, MAX_BATCH));
    },
    rescan: collect,
    stop() {
      stopped = true;
      if (observer) observer.disconnect();
    },
  };

  if (document.body) {
    start();
  } else {
    window.addEventListener('DOMContentLoaded', start, { once: true });
  }
})();

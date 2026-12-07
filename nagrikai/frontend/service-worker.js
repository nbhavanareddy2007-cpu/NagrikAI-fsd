self.addEventListener('push', (event) => {
  let payload = {};
  try {
    payload = event.data ? event.data.json() : {};
  } catch {
    payload = { body: event.data ? event.data.text() : '' };
  }

  const title = payload.title || 'NagrikAI reminder';
  const options = {
    body: payload.body || 'You have a reminder due.',
    data: { url: payload.url || './' },
    tag: payload.tag || 'nagrikai-reminder',
  };
  event.waitUntil(self.registration.showNotification(title, options));
});

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const targetUrl = new URL(
    event.notification.data?.url || './',
    self.registration.scope
  ).href;
  event.waitUntil(
    self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then((clients) => {
      const existing = clients.find((client) =>
        client.url.startsWith(self.registration.scope)
      );
      if (existing) return existing.focus();
      return self.clients.openWindow(targetUrl);
    })
  );
});

// Service worker for the friends' phone page: shows a Web Push message even when the page is closed.
self.addEventListener('push', (event) => {
  let data = {};
  try { data = event.data ? event.data.json() : {}; } catch (e) { data = { title: 'Festival friends', body: event.data ? event.data.text() : '' }; }
  event.waitUntil(self.registration.showNotification(data.title || 'Festival friends', {
    body: data.body || '', tag: data.tag || 'friend-found', renotify: true, vibrate: [200, 100, 200], data: { url: data.url || '/' },
  }));
});
self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  event.waitUntil(clients.matchAll({ type: 'window' }).then((all) => (all.length ? all[0].focus() : clients.openWindow((event.notification.data && event.notification.data.url) || '/'))));
});

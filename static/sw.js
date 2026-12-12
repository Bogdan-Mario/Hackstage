// Service worker for the friends' and staff phone pages: shows a Web Push message even when the page is closed.
self.addEventListener('push', (event) => {
  let data = {};
  try { data = event.data ? event.data.json() : {}; } catch (e) { data = { body: event.data ? event.data.text() : '' }; }
  event.waitUntil(self.registration.showNotification(data.title || 'V.A.L.I.', {
    body: data.body || '', tag: data.tag || 'vali', renotify: true, vibrate: [200, 100, 200], data: { url: data.url || '/' },
    icon: '/static/vali-icon-192.png',
  }));
});
self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const url = (event.notification.data && event.notification.data.url) || '/';
  // reuse an open window of this site, but take it to the page the message is about (e.g. the event to act on)
  event.waitUntil(clients.matchAll({ type: 'window', includeUncontrolled: true }).then((all) => {
    const win = all[0];
    if (!win) return clients.openWindow(url);
    return (win.navigate ? win.navigate(url).catch(() => win) : Promise.resolve(win)).then((w) => (w || win).focus());
  }));
});

"use strict";

self.addEventListener("push", event => {
  let message = "Новое уведомление";
  try { message = event.data?.json()?.message || message; } catch (error) { /* optional data */ }
  event.waitUntil(self.registration.showNotification("Помощник судьи", { body: message }));
});

self.addEventListener("notificationclick", event => {
  event.notification.close();
  event.waitUntil((async () => {
    const clients = await self.clients.matchAll({ type: "window" });
    if (clients.length) {
      await clients[0].navigate("/#notifications=1");
      return clients[0].focus();
    }
    return self.clients.openWindow("/#notifications=1");
  })());
});

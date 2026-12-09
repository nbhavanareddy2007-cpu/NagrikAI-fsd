import { api } from './api.js';

function decodeApplicationServerKey(value) {
  const padding = '='.repeat((4 - (value.length % 4)) % 4);
  const base64 = `${value}${padding}`.replace(/-/g, '+').replace(/_/g, '/');
  const raw = atob(base64);
  return Uint8Array.from(raw, (character) => character.charCodeAt(0));
}

export async function enableBrowserPush() {
  if (
    !('serviceWorker' in navigator) ||
    !('PushManager' in window) ||
    !('Notification' in window)
  ) {
    throw new Error('This browser does not support push notifications.');
  }

  const systemStatus = await api.getSystemStatus();
  if (!systemStatus.pushConfigured || !systemStatus.vapidPublicKey) {
    throw new Error('Browser push is not configured on this server.');
  }

  const permission = await Notification.requestPermission();
  if (permission !== 'granted') {
    // 'denied' is remembered by the browser: only the site settings can undo it.
    const error = new Error('Allow browser notifications to enable reminder alerts.');
    error.code = permission === 'denied' ? 'push_permission_denied' : 'push_permission_dismissed';
    throw error;
  }

  const scriptUrl = new URL('../service-worker.js', import.meta.url);
  const registration = await navigator.serviceWorker.register(scriptUrl);
  let subscription = await registration.pushManager.getSubscription();
  if (!subscription) {
    subscription = await registration.pushManager.subscribe({
      userVisibleOnly: true,
      applicationServerKey: decodeApplicationServerKey(systemStatus.vapidPublicKey),
    });
  }
  await api.savePushSubscription(subscription.toJSON());
}

export async function disableBrowserPush() {
  if (!('serviceWorker' in navigator)) return;
  const scopeUrl = new URL('../', import.meta.url);
  const registration = await navigator.serviceWorker.getRegistration(scopeUrl);
  if (!registration) return;

  const subscription = await registration.pushManager.getSubscription();
  if (!subscription) return;

  await api.removePushSubscription(subscription.endpoint);
  await subscription.unsubscribe();
}

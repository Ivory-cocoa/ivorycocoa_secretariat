// Service worker de « Remise des chèques » (version web, PWA).
//
// Stratégie : LE RÉSEAU D'ABORD pour tous les fichiers de l'application
// (le serveur répond 304 s'ils n'ont pas changé : une mise à jour est donc
// prise au rechargement suivant), et la dernière version reçue EN SECOURS
// quand le réseau manque : l'application s'ouvre hors ligne et les remises
// en attente (IndexedDB) partent au retour du réseau.
//
// Non interceptés : l'API (/api/…, hors de la portée /secretariat/app/),
// version.json (toujours lu sur le serveur) et tout ce qui n'est pas GET.
// Polices de Google (fonts.gstatic.com) : cache d'abord.
'use strict';

const CACHE = 'remise-cheques-app';
const FONTS = 'remise-cheques-polices';
const SCOPE = new URL('./', self.location).pathname;

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE)
      .then((cache) => cache.addAll(['./', 'index.html', 'flutter_bootstrap.js',
        'main.dart.js', 'manifest.json']).catch(() => undefined))
      .then(() => self.skipWaiting()));
});

self.addEventListener('activate', (event) => {
  event.waitUntil((async () => {
    const keep = new Set([CACHE, FONTS]);
    for (const name of await caches.keys()) {
      if (!keep.has(name)) await caches.delete(name);
    }
    await self.clients.claim();
  })());
});

// Fichiers chargés par la page avant que le service worker la contrôle
// (première visite) : gardés à leur tour.
self.addEventListener('message', (event) => {
  const data = event.data || {};
  if (data.type !== 'cache-urls' || !Array.isArray(data.urls)) return;
  event.waitUntil((async () => {
    const cache = await caches.open(CACHE);
    for (const raw of data.urls.slice(0, 200)) {
      try {
        const url = new URL(raw, self.location);
        url.hash = '';
        if (url.origin !== self.location.origin || !url.pathname.startsWith(SCOPE)) continue;
        if (url.pathname.endsWith('/version.json')) continue;
        if (await cache.match(url.href)) continue;
        const response = await fetch(url.href);
        if (response.ok) await cache.put(url.href, response);
      } catch (e) {
        // Fichier non gardé : il le sera à sa prochaine lecture.
      }
    }
  })());
});

self.addEventListener('fetch', (event) => {
  const request = event.request;
  if (request.method !== 'GET') return;
  const url = new URL(request.url);

  if (url.hostname === 'fonts.gstatic.com' || url.hostname === 'fonts.googleapis.com') {
    event.respondWith(caches.open(FONTS).then(async (cache) => {
      const hit = await cache.match(request);
      if (hit) return hit;
      const response = await fetch(request);
      if (response.ok || response.type === 'opaque') cache.put(request, response.clone());
      return response;
    }));
    return;
  }

  if (url.origin !== self.location.origin || !url.pathname.startsWith(SCOPE)) return;
  if (url.pathname.endsWith('/version.json')) return;

  event.respondWith((async () => {
    const cache = await caches.open(CACHE);
    try {
      const response = await fetch(request);
      if (response.ok) {
        await cache.put(request, response.clone());
      } else if (response.status >= 500) {
        // Serveur en difficulté : la dernière copie plutôt qu'une erreur.
        const hit = await cache.match(request, { ignoreSearch: true });
        if (hit) return hit;
      }
      return response;
    } catch (error) {
      const hit = await cache.match(request, { ignoreSearch: true });
      if (hit) return hit;
      if (request.mode === 'navigate') {
        const shell = await cache.match('index.html', { ignoreSearch: true });
        if (shell) return shell;
      }
      throw error;
    }
  })());
});

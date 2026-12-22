{{flutter_js}}
{{flutter_build_config}}

// Sans le service worker de Flutter (obsolète, il se désinscrit) : celui
// de l'application est sw.js, enregistré par index.html.
_flutter.loader.load({
  onEntrypointLoaded: async function (engineInitializer) {
    const appRunner = await engineInitializer.initializeEngine();
    const loading = document.getElementById('chargement');
    if (loading) loading.remove();
    await appRunner.runApp();
  },
});

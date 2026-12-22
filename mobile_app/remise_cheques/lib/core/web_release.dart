/// Version de l'application web (PWA) publiée sur le serveur : lue dans
/// `version.json`, que Flutter écrit à chaque construction.
class WebRelease {
  const WebRelease(this.version, this.buildNumber);

  final String version;
  final int buildNumber;

  static WebRelease? fromJson(dynamic raw) {
    if (raw is! Map) return null;
    final build = int.tryParse('${raw['build_number'] ?? ''}');
    final version = '${raw['version'] ?? ''}';
    if (build == null || version.isEmpty) return null;
    return WebRelease(version, build);
  }

  bool isNewerThan(int currentBuild) => buildNumber > currentBuild;
}

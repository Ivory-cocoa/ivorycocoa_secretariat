/// Prise de vue de la décharge. Android : scanner de documents (cadrage et
/// redressement automatiques), appareil photo en repli. Web : fichier ou
/// appareil photo du navigateur.
library;

export 'capture_web.dart' if (dart.library.io) 'capture_io.dart';

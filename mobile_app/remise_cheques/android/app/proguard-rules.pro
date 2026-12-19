# Scanner de documents (ML Kit, services Google Play).
#
# Sans ces règles, l'optimisation de l'APK de publication (R8) casse le
# scanner : « NullPointerException » dès l'ouverture, et l'application se
# rabat sur le simple appareil photo (constaté le 19/12/2026 sur émulateur,
# l'APK de débogage, lui, ouvrait bien le scanner).
-keep class com.google.mlkit.** { *; }
-keep interface com.google.mlkit.** { *; }
-keep class com.google.android.gms.internal.mlkit_** { *; }
-keep class com.google.android.gms.common.** { *; }
-keep class com.google.android.gms.tasks.** { *; }
-keep class com.google.android.gms.dynamite.** { *; }
-keep class com.google.android.gms.dynamic.** { *; }
-keep class com.google_mlkit_document_scanner.** { *; }
-keep class com.google_mlkit_commons.** { *; }
-dontwarn com.google.mlkit.**

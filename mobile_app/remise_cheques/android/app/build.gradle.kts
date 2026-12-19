import java.io.FileInputStream
import java.util.Properties

plugins {
    id("com.android.application")
    // The Flutter Gradle Plugin must be applied after the Android and Kotlin Gradle plugins.
    id("dev.flutter.flutter-gradle-plugin")
}

// Signature de publication ICP : android/key.properties (hors dépôt, créé
// par create_release_key.sh, même clé que les autres applications d'ICP).
// Absent : signature de débogage (APK d'essai, à ne pas diffuser).
val keyPropertiesFile = rootProject.file("key.properties")
val keyProperties = Properties().apply {
    if (keyPropertiesFile.exists()) load(FileInputStream(keyPropertiesFile))
}

android {
    namespace = "ci.ivorycocoa.remise_cheques"
    compileSdk = flutter.compileSdkVersion
    ndkVersion = flutter.ndkVersion

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    defaultConfig {
        applicationId = "ci.ivorycocoa.remise_cheques"
        // APK de TEST (serveur local en http) : RC_TEST_BUILD=1 (build_apk.sh
        // le pose quand BASE_URL commence par http://). Il s'installe à côté
        // de l'application de production (identifiant .test, nom « (test) ») ;
        // seul lui autorise le HTTP non chiffré.
        val testBuild = System.getenv("RC_TEST_BUILD") == "1"
        if (testBuild) applicationIdSuffix = ".test"
        manifestPlaceholders["appLabel"] =
            if (testBuild) "Remise des chèques (test)" else "Remise des chèques"
        manifestPlaceholders["usesCleartextTraffic"] = testBuild.toString()
        minSdk = flutter.minSdkVersion
        targetSdk = flutter.targetSdkVersion
        versionCode = flutter.versionCode
        versionName = flutter.versionName
    }

    signingConfigs {
        create("release") {
            if (keyPropertiesFile.exists()) {
                storeFile = file(keyProperties["storeFile"] as String)
                storePassword = keyProperties["storePassword"] as String
                keyAlias = keyProperties["keyAlias"] as String
                keyPassword = keyProperties["keyPassword"] as String
            }
        }
    }

    buildTypes {
        release {
            signingConfig = if (keyPropertiesFile.exists())
                signingConfigs.getByName("release")
            else
                signingConfigs.getByName("debug")
            // R8 renomme les classes de ML Kit : sans proguard-rules.pro, le
            // scanner de documents plante (NullPointerException) dans l'APK
            // optimisé alors qu'il fonctionne en débogage.
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro",
            )
        }
    }
}

kotlin {
    compilerOptions {
        jvmTarget = org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17
    }
}

flutter {
    source = "../.."
}

/// Accueil : les chèques de mes destinations.
library;

import 'dart:async';

import 'package:flutter/foundation.dart' show kIsWeb;
import 'package:flutter/material.dart';

import '../core/api.dart';
import '../core/apk_update.dart';
import '../core/config.dart';
import '../core/format.dart';
import '../core/models.dart';
import '../core/outbox.dart';
import '../core/session.dart';
import '../core/web_app.dart';
import '../core/web_release.dart';
import 'app_scope.dart';
import 'delivery_screen.dart';
import 'drafts_screen.dart';
import 'theme.dart';
import 'widgets.dart';

class HomeScreen extends StatefulWidget {
  const HomeScreen({super.key});

  @override
  State<HomeScreen> createState() => _HomeScreenState();
}

class _Tab {
  const _Tab(this.scope, this.label, this.icon);
  final String scope;
  final String label;
  final IconData icon;
}

class _HomeScreenState extends State<HomeScreen> with WidgetsBindingObserver {
  Me? _me;
  String? _meError;
  int _tab = 0;
  int? _destination;
  final _search = TextEditingController();
  Timer? _debounce;
  final _lists = <String, _ListState>{};

  /// Téléchargement de la mise à jour : garde sa progression quand /me est
  /// relu (retour au premier plan, actualisation).
  final _updater = ApkUpdater();

  /// Version web (PWA) : version publiée sur le serveur (`version.json`).
  WebRelease? _webRelease;
  bool _reloading = false;

  /// Relit /me toutes les heures, application ouverte : la banderole de mise à
  /// jour apparaît sans redémarrage, et son lien (signé 24 h) reste valable.
  Timer? _meTimer;

  List<_Tab> get _tabs => [
    const _Tab('to_deliver', 'À remettre', Icons.outbox_outlined),
    const _Tab('delivered', 'Remis', Icons.task_alt),
    if (_me?.user.isManager ?? false)
      const _Tab('to_review', 'À vérifier', Icons.fact_check_outlined),
  ];

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      final outbox = AppScope.of(context).outbox;
      outbox.onDelivered = (draft) {
        if (mounted) {
          showMessage(
            context,
            'Remise envoyée : ${draft.label}',
            tone: Tone.success,
          );
          _refresh();
        }
      };
      outbox.process();
      _refresh();
    });
    _meTimer = Timer.periodic(const Duration(hours: 1), (_) {
      if (mounted && !_updater.busy) _loadMe();
    });
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _debounce?.cancel();
    _meTimer?.cancel();
    _updater.dispose();
    _search.dispose();
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) {
      AppScope.of(context).outbox.process();
      _refresh(quiet: true);
    }
  }

  _ListState _list(String scope) => _lists.putIfAbsent(scope, _ListState.new);

  Future<void> _refresh({bool quiet = false}) async {
    await Future.wait([
      _loadMe(),
      _load(_tabs[_tab].scope, reset: true, quiet: quiet),
    ]);
  }

  Future<void> _loadMe() async {
    if (kIsWeb) {
      fetchPublishedWebRelease().then((release) {
        if (mounted && release != null) setState(() => _webRelease = release);
      });
    }
    try {
      final me = await AppScope.of(context).api.me();
      if (mounted) {
        setState(() {
          _me = me;
          _meError = null;
        });
      }
    } on ApiException catch (e) {
      if (mounted) setState(() => _meError = e.message);
    }
  }

  Future<void> _load(
    String scope, {
    bool reset = false,
    bool quiet = false,
  }) async {
    final list = _list(scope);
    if (list.loading) return;
    if (!reset && list.items.length >= list.total) return;
    setState(() {
      list.loading = true;
      if (reset && !quiet) list.error = null;
    });
    try {
      final page = await AppScope.of(context).api.deliveries(
        scope: scope,
        query: _search.text.trim(),
        destinationId: _destination,
        offset: reset ? 0 : list.items.length,
      );
      if (!mounted) return;
      setState(() {
        if (reset) list.items.clear();
        list.items.addAll(page.items);
        list.total = page.total;
        list.loaded = true;
        list.error = null;
      });
    } on ApiException catch (e) {
      if (mounted) setState(() => list.error = e.message);
    } finally {
      if (mounted) setState(() => list.loading = false);
    }
  }

  void _onSearch(String _) {
    _debounce?.cancel();
    _debounce = Timer(const Duration(milliseconds: 400), () {
      for (final l in _lists.values) {
        l.loaded = false;
      }
      _load(_tabs[_tab].scope, reset: true);
    });
  }

  void _setDestination(int? id) {
    setState(() => _destination = id);
    for (final l in _lists.values) {
      l.loaded = false;
    }
    _load(_tabs[_tab].scope, reset: true);
  }

  Future<void> _open(Delivery d) async {
    final changed = await Navigator.of(context).push<bool>(
      MaterialPageRoute(
        builder: (_) => DeliveryScreen(deliveryId: d.id, preview: d),
      ),
    );
    if (changed == true) _refresh(quiet: true);
  }

  @override
  Widget build(BuildContext context) {
    final scope = AppScope.of(context);
    final tabs = _tabs;
    if (_tab >= tabs.length) _tab = 0;
    final current = _list(tabs[_tab].scope);
    if (!current.loaded && !current.loading && current.error == null) {
      WidgetsBinding.instance.addPostFrameCallback(
        (_) => _load(tabs[_tab].scope, reset: true),
      );
    }
    final outdated =
        _me != null &&
        _me!.minAppVersion.isNotEmpty &&
        compareVersions(AppConfig.version, _me!.minAppVersion) < 0;
    // Web : la mise à jour est un rechargement (pas d'APK).
    final update = kIsWeb ? null : _me?.update;
    final updateAvailable =
        update != null && update.isNewerThan(AppConfig.versionCode);
    final webUpdate = _webRelease;
    final webUpdateAvailable =
        webUpdate != null && webUpdate.isNewerThan(AppConfig.versionCode);

    return Scaffold(
      appBar: AppBar(
        title: const Text('Remise des chèques'),
        actions: [
          IconButton(
            tooltip: 'Actualiser',
            icon: const Icon(Icons.refresh),
            onPressed: () => _refresh(),
          ),
          _Menu(session: scope.session, me: _me),
        ],
      ),
      bottomNavigationBar: NavigationBar(
        selectedIndex: _tab,
        onDestinationSelected: (i) => setState(() => _tab = i),
        destinations: [
          for (final t in tabs)
            NavigationDestination(
              icon: Badge(
                isLabelVisible:
                    t.scope == 'to_review' && (_me?.toReview ?? 0) > 0,
                label: Text('${_me?.toReview ?? ''}'),
                child: Icon(t.icon),
              ),
              label: t.label,
            ),
        ],
      ),
      body: RefreshIndicator(
        onRefresh: _refresh,
        child: NotificationListener<ScrollNotification>(
          onNotification: (n) {
            if (n.metrics.pixels > n.metrics.maxScrollExtent - 300) {
              _load(tabs[_tab].scope);
            }
            return false;
          },
          child: CustomScrollView(
            physics: const AlwaysScrollableScrollPhysics(),
            slivers: [
              SliverPadding(
                padding: const EdgeInsets.fromLTRB(16, 16, 16, 4),
                sliver: SliverList.list(
                  children: [
                    if (outdated)
                      Padding(
                        padding: const EdgeInsets.only(bottom: 12),
                        child: Banner2(
                          tone: Tone.danger,
                          title: 'Mettez l’application à jour',
                          body:
                              'Cette version (${AppConfig.version}) n’est plus acceptée : '
                              '${kIsWeb ? 'rechargez-la pour passer à' : 'installez'} la version ${_me!.minAppVersion} ou plus récente'
                              '${updateAvailable || webUpdateAvailable ? ' avec « Mettre à jour » ci-dessous.' : '.'}',
                        ),
                      ),
                    if (webUpdateAvailable)
                      Padding(
                        padding: const EdgeInsets.only(bottom: 12),
                        child: Banner2(
                          tone: Tone.info,
                          icon: Icons.system_update,
                          title:
                              'Nouvelle version ${webUpdate.version} disponible',
                          body: 'Les remises en attente sont conservées.',
                          action: FilledButton(
                            onPressed: _reloading
                                ? null
                                : () {
                                    setState(() => _reloading = true);
                                    reloadForUpdate();
                                  },
                            child: const Text('Mettre à jour'),
                          ),
                        ),
                      ),
                    if (kIsWeb && !isInstalledWebApp)
                      const Padding(
                        padding: EdgeInsets.only(bottom: 12),
                        child: Banner2(
                          tone: Tone.warning,
                          icon: Icons.add_to_home_screen,
                          title:
                              'Installez l’application sur l’écran d’accueil',
                          body:
                              'Sur iPhone : Safari › Partager › « Sur l’écran d’accueil ». '
                              'Sinon, Safari peut effacer les remises en attente '
                              'après quelques jours sans visite.',
                        ),
                      ),
                    if (updateAvailable)
                      Padding(
                        padding: const EdgeInsets.only(bottom: 12),
                        child: UpdateBanner(
                          update: update,
                          currentVersionCode: AppConfig.versionCode,
                          updater: _updater,
                        ),
                      ),
                    if (_meError != null && _me == null)
                      Padding(
                        padding: const EdgeInsets.only(bottom: 12),
                        child: Banner2(tone: Tone.danger, title: _meError!),
                      ),
                    ListenableBuilder(
                      listenable: scope.outbox,
                      builder: (context, _) =>
                          _DraftsBanner(outbox: scope.outbox),
                    ),
                    if (_me != null)
                      _Summary(
                        me: _me!,
                        onTapReview: () => setState(() => _tab = 2),
                      ),
                    if ((_me?.destinations.length ?? 0) > 1)
                      _destinationChips(),
                    const SizedBox(height: 8),
                    TextField(
                      controller: _search,
                      onChanged: _onSearch,
                      textInputAction: TextInputAction.search,
                      decoration: InputDecoration(
                        hintText: 'N° de chèque, bénéficiaire, référence…',
                        prefixIcon: const Icon(Icons.search),
                        suffixIcon: _search.text.isEmpty
                            ? null
                            : IconButton(
                                icon: const Icon(Icons.clear),
                                onPressed: () {
                                  _search.clear();
                                  _onSearch('');
                                },
                              ),
                      ),
                    ),
                    const SizedBox(height: 8),
                  ],
                ),
              ),
              ..._listSlivers(tabs[_tab], current),
            ],
          ),
        ),
      ),
    );
  }

  Widget _destinationChips() {
    return Padding(
      padding: const EdgeInsets.only(top: 12),
      child: Wrap(
        spacing: 8,
        children: [
          ChoiceChip(
            label: const Text('Toutes'),
            selected: _destination == null,
            onSelected: (_) => _setDestination(null),
          ),
          for (final d in _me!.destinations)
            ChoiceChip(
              label: Text('${d.name} (${d.toDeliver})'),
              selected: _destination == d.id,
              onSelected: (_) => _setDestination(d.id),
            ),
        ],
      ),
    );
  }

  List<Widget> _listSlivers(_Tab tab, _ListState list) {
    if (list.error != null && list.items.isEmpty) {
      return [
        SliverFillRemaining(
          hasScrollBody: false,
          child: EmptyState(
            icon: Icons.cloud_off,
            title: list.error!,
            action: OutlinedButton.icon(
              onPressed: () => _load(tab.scope, reset: true),
              icon: const Icon(Icons.refresh),
              label: const Text('Réessayer'),
            ),
          ),
        ),
      ];
    }
    if (!list.loaded && list.loading) {
      return [
        const SliverFillRemaining(
          hasScrollBody: false,
          child: Center(child: CircularProgressIndicator()),
        ),
      ];
    }
    if (list.items.isEmpty) {
      final searching = _search.text.trim().isNotEmpty;
      return [
        SliverFillRemaining(
          hasScrollBody: false,
          child: EmptyState(
            icon: searching ? Icons.search_off : Icons.inbox_outlined,
            title: searching
                ? 'Aucun chèque ne correspond.'
                : switch (tab.scope) {
                    'to_deliver' => 'Aucun chèque à remettre.',
                    'to_review' => 'Aucune décharge à vérifier.',
                    _ => 'Aucun chèque remis pour l’instant.',
                  },
          ),
        ),
      ];
    }
    return [
      SliverPadding(
        padding: const EdgeInsets.fromLTRB(16, 4, 16, 24),
        sliver: SliverList.separated(
          itemCount: list.items.length + 1,
          separatorBuilder: (_, _) => const SizedBox(height: 10),
          itemBuilder: (context, i) {
            if (i == list.items.length) {
              return Padding(
                padding: const EdgeInsets.all(8),
                child: Center(
                  child: list.loading
                      ? const CircularProgressIndicator()
                      : Text(
                          '${list.items.length} sur ${list.total}',
                          style: TextStyle(color: context.colors.outline),
                        ),
                ),
              );
            }
            final d = list.items[i];
            return DeliveryCard(delivery: d, onTap: () => _open(d));
          },
        ),
      ),
    ];
  }
}

class _ListState {
  final List<Delivery> items = [];
  int total = 0;
  bool loading = false;
  bool loaded = false;
  String? error;
}

class _Summary extends StatelessWidget {
  const _Summary({required this.me, required this.onTapReview});

  final Me me;
  final VoidCallback onTapReview;

  @override
  Widget build(BuildContext context) {
    Widget tile(
      String label,
      int value,
      Tone tone,
      IconData icon, [
      VoidCallback? onTap,
    ]) {
      final (bg, fg) = context.tone(tone);
      return Expanded(
        child: InkWell(
          onTap: onTap,
          borderRadius: BorderRadius.circular(14),
          child: Container(
            padding: const EdgeInsets.symmetric(vertical: 12, horizontal: 10),
            decoration: BoxDecoration(
              color: bg,
              borderRadius: BorderRadius.circular(14),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Icon(icon, color: fg, size: 20),
                const SizedBox(height: 6),
                Text(
                  '$value',
                  style: TextStyle(
                    color: fg,
                    fontSize: 24,
                    fontWeight: FontWeight.w800,
                  ),
                ),
                Text(label, style: TextStyle(color: fg, fontSize: 12.5)),
              ],
            ),
          ),
        ),
      );
    }

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          'Bonjour ${me.user.name}',
          style: context.text.titleLarge?.copyWith(fontWeight: FontWeight.w700),
        ),
        if (me.destinations.isNotEmpty)
          Text(
            me.destinations.map((d) => d.name).join(' · '),
            style: TextStyle(color: context.colors.onSurfaceVariant),
          ),
        if (me.destinations.isEmpty && me.alertOnly.isNotEmpty)
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: Banner2(
              tone: Tone.warning,
              title: 'Relances seulement',
              body:
                  'Vous recevez les relances de ${me.alertOnly.join(', ')}, '
                  'mais vous n’êtes pas parmi ses secrétaires : vous ne voyez '
                  'donc pas ses chèques. Demandez au Responsable du secrétariat '
                  'de vous inscrire dans « Secrétaires qui remettent les chèques ».',
            ),
          ),
        if (me.destinations.isEmpty && me.alertOnly.isEmpty)
          const Padding(
            padding: EdgeInsets.only(top: 8),
            child: Banner2(
              tone: Tone.warning,
              title: 'Aucune destination',
              body:
                  'Vous n’êtes secrétaire d’aucune destination : demandez au '
                  'Responsable du secrétariat de vous y ajouter.',
            ),
          ),
        const SizedBox(height: 12),
        Row(
          children: [
            tile('À remettre', me.toDeliver, Tone.info, Icons.outbox_outlined),
            const SizedBox(width: 8),
            tile(
              me.critical > 0
                  ? 'En retard, dont ${plural(me.critical, 'critique')}'
                  : 'En retard',
              me.overdue,
              me.critical > 0
                  ? Tone.danger
                  : (me.overdue > 0 ? Tone.warning : Tone.neutral),
              Icons.schedule,
            ),
            const SizedBox(width: 8),
            if (me.user.isManager)
              tile(
                'À vérifier',
                me.toReview,
                me.toReview > 0 ? Tone.warning : Tone.neutral,
                Icons.fact_check_outlined,
                onTapReview,
              )
            else
              tile(
                'Remis aujourd’hui',
                me.deliveredToday,
                Tone.success,
                Icons.task_alt,
              ),
          ],
        ),
        if (!me.aiConfigured)
          const Padding(
            padding: EdgeInsets.only(top: 10),
            child: Banner2(
              tone: Tone.neutral,
              title: 'Contrôle des décharges par l’IA inactif',
              body: 'La décharge sera jointe sans être contrôlée.',
            ),
          ),
      ],
    );
  }
}

class _DraftsBanner extends StatelessWidget {
  const _DraftsBanner({required this.outbox});

  final Outbox outbox;

  @override
  Widget build(BuildContext context) {
    if (outbox.count == 0) return const SizedBox.shrink();
    final review = outbox.drafts
        .where((d) => d.status == DraftStatus.review)
        .length;
    return Padding(
      padding: const EdgeInsets.only(bottom: 12),
      child: Banner2(
        tone: review > 0 ? Tone.warning : Tone.info,
        icon: Icons.cloud_upload_outlined,
        title: '${plural(outbox.count, 'remise')} en attente sur ce téléphone',
        body: review > 0
            ? '${plural(review, 'remise')} à revoir : la décharge n’a pas été reconnue.'
            : (outbox.count > 1
                  ? 'Elles partiront dès que le réseau revient.'
                  : 'Elle partira dès que le réseau revient.'),
        action: TextButton(
          onPressed: () => Navigator.of(
            context,
          ).push(MaterialPageRoute(builder: (_) => const DraftsScreen())),
          child: const Text('Voir'),
        ),
      ),
    );
  }
}

class _Menu extends StatelessWidget {
  const _Menu({required this.session, required this.me});

  final Session session;
  final Me? me;

  @override
  Widget build(BuildContext context) {
    return PopupMenuButton<String>(
      onSelected: (value) async {
        switch (value) {
          case 'light':
            session.setThemeMode(ThemeMode.light);
          case 'dark':
            session.setThemeMode(ThemeMode.dark);
          case 'system':
            session.setThemeMode(ThemeMode.system);
          case 'logout':
            final pending = AppScope.of(context).outbox.count;
            final ok = await showDialog<bool>(
              context: context,
              builder: (ctx) => AlertDialog(
                title: const Text('Se déconnecter ?'),
                content: Text(
                  pending > 0
                      ? pending > 1
                            ? '$pending remises en attente restent sur ce téléphone '
                                  'et partiront à la prochaine connexion.'
                            : 'Une remise en attente reste sur ce téléphone '
                                  'et partira à la prochaine connexion.'
                      : 'Il faudra un nouveau code pour revenir.',
                ),
                actions: [
                  TextButton(
                    onPressed: () => Navigator.pop(ctx, false),
                    child: const Text('Annuler'),
                  ),
                  FilledButton(
                    onPressed: () => Navigator.pop(ctx, true),
                    child: const Text('Se déconnecter'),
                  ),
                ],
              ),
            );
            if (ok == true) await session.signOut();
        }
      },
      itemBuilder: (context) => [
        PopupMenuItem(
          enabled: false,
          child: Text(
            '${session.user?.name ?? ''}\n${me?.company ?? ''} · v${AppConfig.version}',
            style: context.text.bodySmall,
          ),
        ),
        const PopupMenuDivider(),
        CheckedPopupMenuItem(
          value: 'system',
          checked: session.themeMode == ThemeMode.system,
          child: const Text('Thème du téléphone'),
        ),
        CheckedPopupMenuItem(
          value: 'light',
          checked: session.themeMode == ThemeMode.light,
          child: const Text('Thème clair'),
        ),
        CheckedPopupMenuItem(
          value: 'dark',
          checked: session.themeMode == ThemeMode.dark,
          child: const Text('Thème sombre'),
        ),
        const PopupMenuDivider(),
        const PopupMenuItem(
          value: 'logout',
          child: ListTile(
            contentPadding: EdgeInsets.zero,
            leading: Icon(Icons.logout),
            title: Text('Se déconnecter'),
          ),
        ),
      ],
    );
  }
}

/// Single source of truth for product identity. Change here, nowhere else.
/// Working title: "TTM" (display name "Talk to Me"). NOT cleared as a trademark.
abstract class Brand {
  static const String name = 'TTM';
  static const String longName = 'Talk to Me';
  static const String devName = 'TTM Dev';
  static const String packageId = 'com.dpmob.ttm';

  /// Website / support / legal pages hosted by the product owner.
  static const String siteBase = 'https://ttm.dpmob.com';
  static const String privacyUrl = '$siteBase/privacy';
  static const String termsUrl = '$siteBase/terms';
  static const String supportUrl = '$siteBase/support';
  static const String docsUrl = '$siteBase/docs';
  /// TODO(owner): confirm a real mailbox before release.
  static const String supportEmail = 'support@dpmob.com';
  static const String apiBase = '$siteBase/';
  static const String sourceUrl = 'https://github.com/Ex8-ca/ttm';

  /// Hard switch: no analytics/session-replay/support-chat SDK may talk to a third party.
  /// Keep false. Telemetry, if any, goes to the owner's own backend only.
  static const bool thirdPartyTelemetry = false;

  /// Hosted subscription plans / paywalls / referrals are NOT part of TTM (self-hosted, one-time license).
  static const bool hostedPlans = false;

  static const String serverModeLabel = 'My server (Docker / tailnet)';
  static const String serverModeHelp =
      'Audio goes to your TTM server (Docker on your network or tailnet), which transcribes it with the models you configured there.';

  /// Name of the compatible third-party hardware, used only nominatively.
  static const String hardwareName = 'Omi';

  /// Shown on About, in store listings and on the website.
  static const String nonAffiliationNotice =
      '$name is an independent project. It is not affiliated with, endorsed by, or sponsored by '
      'Based Hardware or Omi. "Omi" is a trademark of its respective owner and is used here only to '
      'describe compatible hardware.';

  /// Required by the MIT license of the upstream project this app is derived from.
  static const String upstreamCopyright =
      'Portions of this software are derived from Omi (https://github.com/BasedHardware/omi), '
      'Copyright (c) 2024 Based Hardware Contributors, used under the MIT License.';
}

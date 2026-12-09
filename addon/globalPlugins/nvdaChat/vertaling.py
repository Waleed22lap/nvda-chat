# NVDA Chat - vertalingen.
# De teksten in de code zijn Nederlands. Is er geen vertaling voor de taal van NVDA,
# dan gebruiken we Engels (in plaats van Nederlands), zodat iedereen de add-on kan gebruiken.

import gettext
import os

_LOCALE = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "locale")


def _laad():
	try:
		import languageHandler
		taal = languageHandler.getLanguage() or "en"
	except Exception:
		taal = "en"
	basis = taal.split("_")[0].lower()
	if basis == "nl":
		return gettext.NullTranslations()
	try:
		return gettext.translation("nvda", localedir=_LOCALE, languages=[taal, basis])
	except OSError:
		try:
			return gettext.translation("nvda", localedir=_LOCALE, languages=["en"])
		except OSError:
			return gettext.NullTranslations()


_ = _laad().gettext

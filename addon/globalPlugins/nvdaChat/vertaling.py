# Patron Chat - vertalingen.
# De teksten in de code zijn Nederlands. De taal kies je in de instellingen van Patron Chat:
# automatisch (zoals NVDA), Nederlands, Engels of Arabisch.
# Bij automatisch: is er geen vertaling voor de taal van NVDA, dan gebruiken we Engels.

import gettext
import os

_LOCALE = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "locale")
TALEN = ("auto", "nl", "en", "ar")
_vertaling = None


def gekozen_taal():
	"""De taal uit de instellingen van Patron Chat ('auto', 'nl', 'en' of 'ar')."""
	try:
		import config
		taal = str(config.conf["nvdaChat"]["taal"])
		if taal in TALEN:
			return taal
	except Exception:
		pass
	return "auto"


def _laad():
	taal = gekozen_taal()
	if taal == "auto":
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


def herlaad():
	"""Na het kiezen van een andere taal: nieuwe vensters en meldingen komen in die taal."""
	global _vertaling
	_vertaling = None


def _(tekst):
	global _vertaling
	if _vertaling is None:
		_vertaling = _laad()
	return _vertaling.gettext(tekst)

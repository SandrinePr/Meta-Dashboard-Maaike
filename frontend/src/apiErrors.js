export function apiFailureMessage(status, detail) {
  if (status === 502 || status === 503 || status === 504) {
    return "HAMSTER is tijdelijk onbereikbaar, waarschijnlijk door een herstart. Dit ligt niet aan je internetverbinding. Probeer het over een ogenblik opnieuw.";
  }
  if (typeof detail === "string" && detail.trim()) return detail.trim();
  if (!status) {
    return "Er kwam geen antwoord van HAMSTER. Controleer je internetverbinding en probeer het opnieuw.";
  }
  return `Er ging iets mis in HAMSTER (code ${status}). Probeer het opnieuw.`;
}

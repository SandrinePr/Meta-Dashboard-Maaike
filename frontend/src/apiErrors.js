export function apiFailureMessage(status, detail) {
  if (status === 503) {
    return "HAMSTER is tijdelijk onbereikbaar. Probeer het over een ogenblik opnieuw.";
  }
  if (typeof detail === "string" && detail.trim()) return detail.trim();
  return "De aanvraag is mislukt. Controleer je internetverbinding en probeer het opnieuw.";
}

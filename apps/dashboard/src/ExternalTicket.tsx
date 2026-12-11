type Source = {provider?:string; key?:string; url?:string} | null;
export function externalKey(ticket?:Source) {
  if (!ticket?.key || !['jira','linear'].includes(ticket.provider || '')) return '';
  return (ticket.provider === 'jira' ? 'Jira' : 'Linear') + ' · ' + ticket.key;
}
export function ExternalTicket({ticket}:{ticket?:Source}) {
  const label = externalKey(ticket);
  if (!label) return null;
  return <p>{ticket?.url && /^https:\/\//i.test(ticket.url)
    ? <a href={ticket.url} target="_blank" rel="noopener noreferrer">{label} ↗</a>
    : label}</p>;
}

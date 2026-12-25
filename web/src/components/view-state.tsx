/** What a view shows until it has something to show. */
export function ViewState({ failed, what }: { failed: boolean; what: string }) {
  return (
    <p role="status" className="py-8 text-center text-muted-foreground">
      {failed ? `Could not load ${what}. Trying again…` : `Loading ${what}…`}
    </p>
  )
}

export function Words({ children }: { children: string }) {
  return (
    <blockquote className="border-l-2 pl-3 break-words whitespace-pre-wrap">{children}</blockquote>
  )
}

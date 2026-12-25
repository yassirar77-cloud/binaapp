/** A search box value made safe to place inside a PostgREST `or(...)`
 *  filter: commas, brackets and wildcards would change the filter itself. */
export function safeSearch(value: string): string {
  return value.replace(/[,()%*\\"']/g, ' ').replace(/\s+/g, ' ').trim().slice(0, 60)
}

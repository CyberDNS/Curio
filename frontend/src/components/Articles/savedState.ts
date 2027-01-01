/** The cache key of an article's saved state, as the save button keeps it.
 * The newspaper pages fill it from their article list. */
export const savedStateKey = (articleId: number) => ["articleSaved", articleId];

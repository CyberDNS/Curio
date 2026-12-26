/** Cosine similarity of two embedding vectors; 0 when they cannot be compared */
export function cosineSimilarity(emb1: number[], emb2: number[]): number {
  if (!emb1 || !emb2 || emb1.length !== emb2.length) return 0;
  const dotProduct = emb1.reduce((sum, val, i) => sum + val * emb2[i], 0);
  const mag1 = Math.sqrt(emb1.reduce((sum, val) => sum + val * val, 0));
  const mag2 = Math.sqrt(emb2.reduce((sum, val) => sum + val * val, 0));
  if (mag1 === 0 || mag2 === 0) return 0;
  return dotProduct / (mag1 * mag2);
}

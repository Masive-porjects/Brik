/**
 * Cache de URLs de objeto (blob:...) para el audio de SongStarter.
 *
 * Los elementos <audio> no pueden enviar el header Authorization, por lo que
 * el audio se obtiene con fetch autenticado y se expone al <audio> mediante
 * una URL de objeto. Esta caché centraliza:
 *
 * 1. Dedupe de fetches en vuelo: peticiones concurrentes a la misma URL de
 *    audio comparten una sola promesa.
 * 2. Caché de blob URL: una misma URL de audio se resuelve a una sola
 *    `URL.createObjectURL` mientras viva la generación actual.
 * 3. Contador de generación: al cambiar de beat (o al desmontar) se invalida
 *    toda la caché: se revocan las URLs de objeto antiguas y se descarta el
 *    caché, evitando que un <audio> siga referenciando un blob del beat
 *    anterior o de otro usuario.
 * 4. Revocación explícita: `revoke` libera una URL concreta una vez que el
 *    <audio> ya no la referencia (se limpia `src` antes de revocar).
 *
 * Cada instancia pertenece a un componente SongStarter; al desmontarse se
 * espera que se llame a `revokeAll()` para no fugar blob URLs.
 */

interface CacheEntry {
  blobUrl: string;
  gen: number;
}

export interface BlobUrlCache {
  /**
   * Devuelve una URL de objeto para `audioKey`, obteniendo el blob con
   * `fetchBlob` (autenticado) si no está ya en caché para la generación
   * actual. Las llamadas concurrentes con la misma clave comparten el fetch.
   */
  get: (audioKey: string, fetchBlob: () => Promise<Blob>) => Promise<string>;
  /** Revoca una URL de objeto concreta y la saca del caché. */
  revoke: (blobUrl: string) => void;
  /** Invalida toda la caché: revoca todas las URLs de objeto y descarta las entradas. */
  bumpGeneration: () => void;
  /** Revoca todo y reinicia el contador de generación. */
  revokeAll: () => void;
}

/** Caches with live object URLs, tracked so an identity switch can revoke all of them. */
const activeCaches = new Set<BlobUrlCache>();

export function createBlobUrlCache(): BlobUrlCache {
  let generation = 0;
  const cache = new Map<string, CacheEntry>();
  const inFlight = new Map<string, Promise<Blob>>();

  const revokeObjectUrl = (blobUrl: string) => {
    try {
      URL.revokeObjectURL(blobUrl);
    } catch {
      // La URL puede ya haber sido revocada; no es un error.
    }
  };

  const dropEntry = (blobUrl: string) => {
    for (const [key, entry] of cache) {
      if (entry.blobUrl === blobUrl) {
        cache.delete(key);
        break;
      }
    }
  };

  const api: BlobUrlCache = {
    get: async (audioKey, fetchBlob) => {
      const entry = cache.get(audioKey);
      if (entry && entry.gen === generation) {
        return entry.blobUrl;
      }

      let blobPromise = inFlight.get(audioKey);
      if (!blobPromise) {
        blobPromise = fetchBlob();
        inFlight.set(audioKey, blobPromise);
      }

      let blob: Blob;
      try {
        blob = await blobPromise;
      } finally {
        inFlight.delete(audioKey);
      }

      // Otro llamador concurrente pudo ya cachear la entrada mientras este
      // esperaba el fetch compartido: se reusa su URL de objeto en lugar de
      // crear una segunda para el mismo blob.
      const cached = cache.get(audioKey);
      if (cached && cached.gen === generation) {
        return cached.blobUrl;
      }

      const blobUrl = URL.createObjectURL(blob);
      cache.set(audioKey, { blobUrl, gen: generation });
      return blobUrl;
    },

    revoke: (blobUrl) => {
      revokeObjectUrl(blobUrl);
      dropEntry(blobUrl);
    },

    bumpGeneration: () => {
      generation += 1;
      for (const entry of cache.values()) {
        revokeObjectUrl(entry.blobUrl);
      }
      cache.clear();
    },

    revokeAll: () => {
      for (const entry of cache.values()) {
        revokeObjectUrl(entry.blobUrl);
      }
      cache.clear();
      inFlight.clear();
      generation = 0;
      activeCaches.delete(api);
    },
  };

  activeCaches.add(api);
  return api;
}

/** Revoke every object URL still held by the app (sign-out / user switch). */
export function revokeAllBlobCaches(): void {
  for (const cache of [...activeCaches]) {
    cache.revokeAll();
  }
}

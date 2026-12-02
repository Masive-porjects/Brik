/**
 * blobCache — caché de URLs de objeto (blob:...) para el audio de SongStarter.
 *
 * Propiedades bajo prueba:
 *  - `get` obtiene el blob una vez por clave y devuelve una URL de objeto.
 *  - Las llamadas concurrentes con la misma clave comparten un solo fetch
 *    (dedupe en vuelo).
 *  - `bumpGeneration` invalida todo: revoca las URLs de objeto previas y
 *    descarta el caché.
 *  - `revoke` libera una URL concreta.
 *  - `revokeAll` libera todo y reinicia la generación.
 */
import { describe, it, expect, vi, afterEach, beforeEach } from "vitest";
import {
  createBlobUrlCache,
  revokeAllBlobCaches,
  type BlobUrlCache,
} from "@/adapters/api/blobCache";

// jsdom puede no implementar URL.createObjectURL / revokeObjectURL; las
// stubeamos globalmente para poder observar y controlar las llamadas.
const createObjectURLMock = vi.fn((blob: Blob) => `blob:mock-${Math.random()}`);
const revokeObjectURLMock = vi.fn();

beforeEach(() => {
  Object.defineProperty(URL, "createObjectURL", {
    value: createObjectURLMock,
    writable: true,
    configurable: true,
  });
  Object.defineProperty(URL, "revokeObjectURL", {
    value: revokeObjectURLMock,
    writable: true,
    configurable: true,
  });
});

afterEach(() => {
  vi.restoreAllMocks();
  createObjectURLMock.mockClear();
  revokeObjectURLMock.mockClear();
});

describe("createBlobUrlCache", () => {
  let cache: BlobUrlCache;

  beforeEach(() => {
    cache = createBlobUrlCache();
  });

  afterEach(() => {
    cache.revokeAll();
  });

  it("get obtiene el blob una vez y devuelve una URL de objeto", async () => {
    const fetchBlob = vi.fn().mockResolvedValue(new Blob(["audio"]));
    const url = await cache.get("kick", fetchBlob);
    expect(fetchBlob).toHaveBeenCalledTimes(1);
    expect(url).toContain("blob:mock-");
    expect(createObjectURLMock).toHaveBeenCalled();
  });

  it("get devuelve la URL en caché sin volver a fetchar (misma generación)", async () => {
    const fetchBlob = vi.fn().mockResolvedValue(new Blob(["audio"]));
    const a = await cache.get("kick", fetchBlob);
    const b = await cache.get("kick", fetchBlob);
    expect(a).toBe(b);
    expect(fetchBlob).toHaveBeenCalledTimes(1);
    expect(createObjectURLMock).toHaveBeenCalledTimes(1);
  });

  it("dedupe en vuelo: llamadas concurrentes a la misma clave comparten un fetch", async () => {
    let resolveBlob!: (b: Blob) => void;
    const p = new Promise<Blob>((res) => {
      resolveBlob = res;
    });
    const fetchBlob = vi.fn().mockReturnValue(p);

    const a = cache.get("kick", fetchBlob);
    const b = cache.get("kick", fetchBlob);
    expect(fetchBlob).toHaveBeenCalledTimes(1);

    resolveBlob(new Blob(["audio"]));
    const [urlA, urlB] = await Promise.all([a, b]);
    expect(urlA).toBe(urlB);
  });

  it("revoke libera una URL concreta y la saca del caché", async () => {
    const fetchBlob = vi.fn().mockResolvedValue(new Blob(["audio"]));
    const url = await cache.get("kick", fetchBlob);
    cache.revoke(url);
    expect(revokeObjectURLMock).toHaveBeenCalledWith(url);
    // Una `get` posterior vuelve a fetchar (la entrada se fue de la caché).
    const url2 = await cache.get("kick", fetchBlob);
    expect(fetchBlob).toHaveBeenCalledTimes(2);
  });

  it("bumpGeneration revoca todas las URLs de objeto y descarta el caché", async () => {
    const fetchBlob = vi.fn().mockResolvedValue(new Blob(["audio"]));
    await cache.get("kick", fetchBlob);
    await cache.get("mix", fetchBlob);
    expect(createObjectURLMock).toHaveBeenCalledTimes(2);

    cache.bumpGeneration();
    expect(revokeObjectURLMock).toHaveBeenCalledTimes(2);

    // Tras el bump, las entradas previas se descartan: se re-fetchan.
    await cache.get("kick", fetchBlob);
    expect(fetchBlob).toHaveBeenCalledTimes(3);
  });

  it("revokeAll libera todo y permite seguir usando la caché", async () => {
    const fetchBlob = vi.fn().mockResolvedValue(new Blob(["audio"]));
    await cache.get("kick", fetchBlob);
    await cache.get("mix", fetchBlob);
    cache.revokeAll();
    expect(revokeObjectURLMock).toHaveBeenCalledTimes(2);
    // Tras revokeAll se puede seguir usando la caché.
    const url = await cache.get("kick", fetchBlob);
    expect(url).toContain("blob:mock-");
  });
});

describe("revokeAllBlobCaches", () => {
  it("revoca las URLs de todas las cachés vivas sin tocar las ya liberadas", async () => {
    const first = createBlobUrlCache();
    const second = createBlobUrlCache();
    const fetchBlob = vi.fn().mockResolvedValue(new Blob(["audio"]));
    await first.get("kick", fetchBlob);
    await second.get("mix", fetchBlob);
    expect(createObjectURLMock).toHaveBeenCalledTimes(2);

    revokeAllBlobCaches();
    expect(revokeObjectURLMock).toHaveBeenCalledTimes(2);
  });
});

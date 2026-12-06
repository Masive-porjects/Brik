import { afterEach, describe, expect, it } from "vitest";
import { cleanup, renderHook } from "@testing-library/react";

import { usePlaybackSourceStore, usePublishPlaybackSource, type PlaybackSource } from "./playbackSourceStore";

afterEach(cleanup);

describe("usePublishPlaybackSource", () => {
  it("publishes the Player's source and resets to the original when it unmounts", () => {
    const { rerender, unmount } = renderHook(({ source }: { source: PlaybackSource }) => usePublishPlaybackSource(source), {
      initialProps: { source: "original" as PlaybackSource },
    });
    expect(usePlaybackSourceStore.getState().source).toBe("original");

    rerender({ source: "mastered" });
    expect(usePlaybackSourceStore.getState().source).toBe("mastered");

    unmount();
    expect(usePlaybackSourceStore.getState().source).toBe("original");
  });
});

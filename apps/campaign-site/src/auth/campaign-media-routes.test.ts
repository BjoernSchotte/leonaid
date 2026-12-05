import { describe, expect, it } from "vitest";
import { campaignMediaRoute } from "./campaign-media-routes.mjs";
import { campaignMediaMetadata } from "./campaign-media-http";

const ID = "01M92RK3DCRGTWBWBGD8GDFQTK";

describe("campaign media metadata", () => {
  it("admits PUT on one media item as the alt-text update", () => {
    expect(campaignMediaRoute(`/_emdash/api/media/${ID}`, "PUT")).toBe(
      "update",
    );
    expect(campaignMediaRoute(`/_emdash/api/media/${ID}`, "GET")).toBe("get");
    expect(campaignMediaRoute(`/_emdash/api/media/${ID}`, "DELETE")).toBeNull();
    expect(
      campaignMediaRoute("/_emdash/api/media/not-an-id", "PUT"),
    ).toBeNull();
  });

  it("takes only the alt text", () => {
    expect(
      campaignMediaMetadata.safeParse({ alt: "Gelbes Taxi" }).success,
    ).toBe(true);
    expect(campaignMediaMetadata.safeParse({ alt: "" }).success).toBe(true);
    for (const body of [
      {},
      { alt: "x".repeat(401) },
      { alt: "Taxi", caption: "Unterschrift" },
      { alt: "Taxi", width: 10 },
      { alt: "Taxi", folderId: null },
      { focalX: 0.5, focalY: 0.5 },
    ])
      expect(campaignMediaMetadata.safeParse(body).success).toBe(false);
  });
});

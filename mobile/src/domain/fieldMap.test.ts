import { fieldMapHtml } from "./fieldMap";

describe("fieldMapHtml", () => {
  const person = { latitude: 26.4, longitude: 82.5, name: "</script><img src=x>", status: "offline" };

  it("does not let a name break out of the page's script", () => {
    const html = fieldMapHtml([person], [], null);
    expect(html).not.toContain("</script><img");
    expect(html).toContain("\\u003c/script>\\u003cimg src=x>");
  });

  it("leaves out somebody with no position", () => {
    const html = fieldMapHtml([{ ...person, name: "Nowhere", latitude: 0, longitude: 0 }], [], null);
    expect(html).not.toContain("Nowhere");
  });

  it("goes back to where the reader left the map", () => {
    const html = fieldMapHtml([], [], null, { lat: 26.1, lng: 82.2, zoom: 9 });
    expect(html).toContain('var view = {"lat":26.1,"lng":82.2,"zoom":9};');
  });

  it("carries the farms and the route it is given", () => {
    const html = fieldMapHtml([], [{ latitude: 1, longitude: 2, name: "North Farm" }],
      { polyline: "_p~iF~ps|U", stops: [] });
    expect(html).toContain("North Farm");
    expect(html).toContain("_p~iF~ps|U");
  });
});

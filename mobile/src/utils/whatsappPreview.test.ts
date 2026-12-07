import { emptyFields, previewText, WhatsappTemplateChoice } from "./whatsappPreview";

const template: WhatsappTemplateChoice = {
  id: 3,
  name: "Bird Sale",
  template_name: "bird_sale",
  body_preview: "Dear {{1}}, *{{2}}* birds on {{3}}.",
  params: [
    { name: "CustomerName", value: "Sample Customer" },
    { name: "Quantity", value: "80" },
    { name: "InvoiceDate", value: "" },
  ],
};

describe("WhatsApp preview", () => {
  it("fills the wording and marks a blank field", () => {
    expect(previewText(template)).toBe("Dear Sample Customer, 80 birds on [InvoiceDate].");
    expect(emptyFields(template)).toEqual(["InvoiceDate"]);
  });

  it("has nothing to show without the wording", () => {
    expect(previewText({ ...template, body_preview: "" })).toBe("");
  });
});

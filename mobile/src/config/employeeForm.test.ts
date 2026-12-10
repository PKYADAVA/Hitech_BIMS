import { FORMS } from "./forms";

describe("hr-employees form", () => {
  const form = FORMS["hr-employees"];
  const labels = form.fields.map((f) => f.label);
  const field = (name: string) => form.fields.find((f) => f.name === name)!;

  it("carries every box of the web's Add Employee page, in its order", () => {
    expect(labels).toEqual([
      "Title", "Full Name", "Father Name", "Marital Status", "Gender", "Date of Birth",
      "Designation", "Salary", "Qualification", "Country", "Personal Contact",
      "Warehouse", "Group", "Department", "Shift", "Salary Type", "User Login",
      "Date of Joining", "Report To", "Profile Photo",
      "PAN Card", "Aadhar Number", "Blood Group", "Emergency Contact",
      "Correspondence Address", "Driving License", "Driving License No.",
      "Advance Salary", "Savings Amount", "Bank Name", "Branch Name",
      "Salary Account Number", "IFSC Code",
    ]);
  });

  it("requires what the web requires: a name and a warehouse", () => {
    expect(form.fields.filter((f) => f.required).map((f) => f.name)).toEqual(["full_name", "warehouse"]);
  });

  it("offers the marital statuses the website offers", () => {
    expect(field("marital_status").options?.map((o) => o.value)).toEqual(["Married", "Single", "Divorced"]);
  });

  it("never sends the Relieve flag or the generated Employee ID", () => {
    expect(form.fields.some((f) => f.name === "relieve" || f.name === "employee_id")).toBe(false);
  });

  it("offers only logins nobody else holds", () => {
    expect(field("user").optionsPath).toBe("/hr/employee-logins");
  });
});

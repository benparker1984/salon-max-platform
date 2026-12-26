package uk.co.salonmax.customer;
public final class SalonScopeTest {
 public static void main(String[] args) {
  String host="https://www.salonmax.co.uk", tenant="business_a";
  assert SalonScope.entryCode(host+"/salon/business_a/customer-entry").equals(tenant);
  for(String url:new String[]{"http://www.salonmax.co.uk/salon/business_a/customer-entry",host+"/salon/business_a/customer-entry?next=business_b",host+"/salon/business_a/customer-entry#x",host+"/salon/business_a/customer-entry/", "https://www.salonmax.co.uk.evil.test/salon/business_a/customer-entry"}) assert SalonScope.entryCode(url)==null:url;
  for(String path:new String[]{"", "customer", "customer/top-up", "customer/history", "customer/delete-account", "customer/information/privacy", "preferences", "buy", "logout", "activate/token"}) assert SalonScope.allows(host+"/salon/"+tenant+"/"+path,tenant):path;
  for(String path:new String[]{"/salon/business_b/customer", "/salon/business_ab/customer", "/salon/", "/platform", "/salon/business_a/../business_b/customer", "/salon/business_a/customer%2f..%2fbusiness_b", "/salon/business_a/customer/%2e%2e/business_b", "/salon/business_a/customer/%252e%252e/business_b"}) assert !SalonScope.allows(host+path,tenant):path;
  for(String url:new String[]{"https://evil.test/salon/business_a/customer", "https://user@www.salonmax.co.uk/salon/business_a/customer", "http://www.salonmax.co.uk/salon/business_a/customer", "https://www.salonmax.co.uk:8443/salon/business_a/customer"}) assert !SalonScope.allows(url,tenant):url;
  assert !SalonScope.allows(host+"/salon/business_a/customer", "");
  assert SalonScope.externalCheckout("https://checkout.stripe.com/c/pay/example");
  assert !SalonScope.externalCheckout("https://checkout.stripe.com.evil.test/c/pay/example");
  assert !SalonScope.externalCheckout("http://checkout.stripe.com/c/pay/example");
  System.out.println("Android salon policy: QR links, tenant isolation, traversal and checkout boundaries passed");
 }
}

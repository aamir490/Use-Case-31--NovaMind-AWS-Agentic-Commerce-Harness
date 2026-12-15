// Candidate only; bind the exact generated Gateway ARN and validate against its discovered MCP manifest.
// Catalog targets have no customer/order/return tools. This policy is not an ownership boundary.
permit(
  principal,
  action in [
    AgentCore::Action::"commerce-catalog___search_products",
    AgentCore::Action::"commerce-catalog___get_product_details",
    AgentCore::Action::"commerce-catalog___compare_products",
    AgentCore::Action::"commerce-catalog___check_inventory",
    AgentCore::Action::"commerce-catalog___search_store_policies"
  ],
  resource == AgentCore::Gateway::"__GATEWAY_ARN_AFTER_PHASE_A__"
);
